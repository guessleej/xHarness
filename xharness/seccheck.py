"""Secret-handling self-check: one page an operator can open to see whether
this install would survive a security review, in plain language, with the
fix next to each finding.

The three rules it checks against:
  1. an environment variable is not a place to keep a secret -- it shows up
     in `docker inspect`, /proc/<pid>/environ and any env dump, so a file
     (0600, or /run/secrets) is the safe form and env is a fallback
  2. secrets travel in an Authorization header, never in a URL, where access
     logs, proxies and error messages would keep a copy
  3. anything the program must read back in clear text is stored encrypted,
     and file permissions are the last line when it is not

It never prints or returns a secret's value: only whether one is in the
wrong place, and what to do about it.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from typing import Any

from .config import _find_config_file
from .identity import audit_file, users_file
from .session import harness_home, sessions_dir

PASS, WARN, FAIL = "pass", "warn", "fail"
# Keys whose value is a secret if it appears literally in a config file.
INLINE_SECRET = re.compile(
    r'^\s*(api_key|apikey|password|passwd|secret|token|bot_token|client_secret)\s*=\s*["\']?[^"\'\s#][^"\'\n]*',
    re.IGNORECASE | re.MULTILINE,
)
SECRET_IN_URL = re.compile(r'[?&](api[-_]?key|key|token|access_token|password)=', re.IGNORECASE)
WEAK_VALUES = {"changeme", "password", "secret", "token", "test", "admin", "xharness", "123456"}


def _mode(path: str) -> int | None:
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return None


def _group_or_world_readable(path: str) -> bool | None:
    mode = _mode(path)
    return None if mode is None else bool(mode & 0o077)


def in_container() -> bool:
    """Set by the image's Dockerfile; a host install never has it."""
    return os.environ.get("XHARNESS_CONTAINER") == "1"


def _item(key: str, title: str, state: str, detail: str, fix: str = "") -> dict[str, str]:
    return {"id": key, "title": title, "state": state, "detail": detail, "fix": fix}


def _routing_items(config: Any) -> list[dict[str, str]]:
    """What automatic routing lets leave this install: only when routing is on."""
    raw = getattr(config, "routing", None) or {}
    if not raw.get("enabled"):
        return []
    from .llm import hosting_of
    from .router import RouteConfig

    try:
        route = RouteConfig.from_config(config)
    except ValueError as error:
        return [_item("routing-config", "自動路由的設定有誤", FAIL, f"設定檔的[routing]載入失敗：{error}", "照訊息修正後重新啟動。")]
    items: list[dict[str, str]] = []
    public = [m.name for m in route.models if m.public]
    if not public:
        items.append(_item("routing-external", "自動路由只用地端與私有模型", PASS,
                           "路由清單裡沒有外部模型，請求不會離開你自己的機器與網路。", ""))
    elif route.external_sees == "all":
        items.append(_item(
            "routing-external", "外部模型看得到本機檔案與工具結果", WARN,
            f"{'、'.join(public)}是外部模型，而external_sees = \"all\"：讀過的檔案、工具結果、附件與圖片都可能送出去"
            "（個資與機密仍會依規則擋下）。",
            "改成external_sees = \"prompt\"：外部模型只看得到你打的字，一碰到本機內容就改用地端或私有模型。"))
    else:
        items.append(_item(
            "routing-external", "外部模型只看得到你打的字", PASS,
            f"{'、'.join(public)}是外部模型；讀過的檔案、工具結果、附件與圖片、以及含個資或金鑰的內容一律不送，"
            "送出時用精簡的系統提示（不含專案指示檔與記憶）。", ""))
    miscast = [m.name for m in route.models if m.where != "public" and hosting_of(m.adapter.base_url) == "external"]
    if miscast:
        items.append(_item(
            "routing-where", "宣告為地端或私有、但位址看起來在外部", WARN,
            f"{'、'.join(miscast)}的where不是public，位址卻不在私有網段。如果這是你自己的VPN或Tailscale位址就沒問題；"
            "如果是雲端服務，個資規則就不會替它把關。",
            "確認位址真的在你控制的網路內；不是的話把where改成public。"))
    cn = [m.name for m in route.models if m.origin == "cn"]
    if cn and "cn" not in route.deny_origins:
        items.append(_item(
            "routing-origin", "中國來源的模型可以被路由到", WARN,
            f"{'、'.join(cn)}標了origin = \"cn\"，而deny_origins沒有擋它。政府案與對客交付的系統不得使用中國來源的模型。",
            "交付用的設定加上deny_origins = [\"cn\"]；只有內部研究用的設定才可以放行。"))
    elif cn:
        items.append(_item("routing-origin", "中國來源的模型不會被路由到", PASS,
                           f"{'、'.join(cn)}標了origin = \"cn\"，deny_origins已擋下。", ""))
    return items


def _channel_items() -> list[dict[str, str]]:
    """Notification channels saved on the web page: encrypted, private files, and what leaves the machine."""
    from .channels import KEY_SECRET_PATH, PREFIX, TYPES, crypto_available, key_file, load_saved

    saved = load_saved()
    if not saved:
        return []
    items = []
    plain = [str(c.get("name")) for c in saved if not str(c.get("secret") or "").startswith(PREFIX)]
    items.append(_item(
        "channels-encrypted", "通知頻道的金鑰加密保存", FAIL if plain else PASS,
        f"{'、'.join(plain)}的金鑰沒有加密。" if plain else f"{len(saved)}個頻道的金鑰都以AES-256-GCM加密保存。",
        "到「管理 > 通知頻道」編輯該頻道，重新貼一次金鑰。" if plain else "",
    ))
    if not crypto_available():
        items.append(_item(
            "channels-crypto", "通知頻道無法解密", FAIL,
            "這台伺服器缺少加密套件，已存的頻道解不開，不會發出任何通知。",
            "pip install cryptography後重新啟動xharness。",
        ))
    from .channels import channels_file
    for key, label, path in (("channels-file", "通知頻道設定檔權限", channels_file()),
                             ("channels-key", "通知頻道加密金鑰檔權限", key_file()),
                             ("channels-key-secret", "通知頻道加密金鑰（掛載）權限", KEY_SECRET_PATH)):
        exposed = _group_or_world_readable(path)
        if exposed is None:
            continue
        items.append(_item(
            key, label, FAIL if exposed else PASS,
            f"{path} {'其他使用者讀得到' if exposed else '只有擁有者讀得到（0600）'}。",
            f"chmod 600 {path}" if exposed else "",
        ))
    outside = [f"{c.get('name')}（{TYPES.get(str(c.get('type')), c.get('type'))}）" for c in saved
               if c.get("enabled", True) and c.get("include_text") and c.get("type") != "telegram"]
    items.append(_item(
        "channels-content", "通知是否把回覆內容送出這台機器", WARN if outside else PASS,
        f"{'、'.join(outside)}會附上回覆內容，內容會經過該服務的伺服器。" if outside
        else "LINE與Teams頻道只送標題與連結，回覆內容留在本機。",
        "公務或含個資的內容，到「管理 > 通知頻道」取消勾選「附上回覆內容」。" if outside else "",
    ))
    return items


def _superagent_items(agent: Any) -> list[dict[str, str]]:
    """The resident agent: who may start work, whether writes wait for a person, and where its tokens live."""
    if agent is None:
        return []
    import os

    settings = agent.settings
    items = []
    writes = settings.get("writes") == "auto"
    items.append(_item(
        "superagent-writes", "常駐代理對外寫入是否先經人核准", WARN if writes else PASS,
        "已接下的工作會直接在GitHub或群組留言、開PR，不經人核准。" if writes else "每一則留言、回覆與PR都等人在網頁或Telegram按核准。",
        "到「常駐代理 > 設定 > 對外寫入」改回「每一則都要核准」。" if writes else "",
    ))
    from_env = [sid for sid, s in settings["sources"].items() if s["kind"] == "github"
                and not s["config"].get("token_file") and not agent.store.kv(f"secret:{sid}:token")
                and os.environ.get(f"XHARNESS_SUPERAGENT_{sid.upper().replace('-', '_')}_TOKEN")]
    items.append(_item(
        "superagent-token", "常駐代理的GitHub權杖存放方式", WARN if from_env else PASS,
        f"{'、'.join(from_env)}的權杖從環境變數讀，會出現在行程環境與容器檢視裡。" if from_env
        else "權杖加密保存或以檔案掛載，工作代理與模型都拿不到。",
        "到「常駐代理 > 設定」貼上權杖（加密保存），或改用token_file掛載檔案，再移除環境變數。" if from_env else "",
    ))
    nobody = [sid for sid in settings["sources"] if not (settings["policy"]["sources"].get(sid) or {}).get("allowed")]
    if nobody:
        items.append(_item(
            "superagent-allowed", "常駐代理的名單", WARN,
            f"來源{'、'.join(nobody)}沒有設定誰能叫代理；只會依准入表與主動規則行事。",
            "到「常駐代理 > 設定 > 誰能叫它」加入同事的帳號。",
        ))
    return items


def _tls_items(certs: Any, loopback: bool) -> list[dict[str, str]]:
    """Transport encryption: the page and every password typed into it travel over https."""
    if certs is None:
        if loopback:
            return [_item("tls", "只在本機使用http", PASS, "只綁127.0.0.1，連線不經過網路，不需要憑證。")]
        return [_item("tls", "網頁只有http", FAIL, "登入密碼與權杖在網路上以明文傳送，同網段的人都看得到。",
                      "安裝xharness[secure]後重新啟動（預設對外即用https），或加上--tls on。")]
    cur = certs.current()
    if cur is None:
        return [_item("tls", "讀不到目前的憑證", FAIL, "憑證檔不見或損毀。", "到「管理 → HTTPS與憑證」按「重產暫用自簽」或上傳正式憑證。")]
    items = []
    days, until = cur["daysLeft"], cur["validToTaipei"]
    if days < 0:
        items.append(_item("tls", "HTTPS憑證已過期", FAIL, f"{until}（台北時間）過期，使用者連線會看到憑證錯誤。",
                           "向憑證廠商續約後到「管理 → HTTPS與憑證」上傳。"))
    elif cur["selfSigned"]:
        items.append(_item("tls", "HTTPS用的是暫用自簽憑證", WARN,
                           f"連線已加密，但瀏覽器會出現安全警告；{until}（台北時間）到期。",
                           "到「管理 → HTTPS與憑證」上傳憑證廠商或貴單位CA簽發的憑證，或在那裡產生CSR申請。"))
    elif days <= 30:
        items.append(_item("tls", "HTTPS憑證快到期", WARN, f"剩{days}天，{until}（台北時間）到期，發行者{cur['issuer']}。",
                           "向憑證廠商續約後到「管理 → HTTPS與憑證」上傳。"))
    else:
        items.append(_item("tls", "HTTPS使用正式憑證", PASS, f"發行者{cur['issuer']}，剩{days}天，{until}（台北時間）到期。"))
    exposed = _group_or_world_readable(certs.key_path)
    if exposed:
        items.append(_item("tls-key", "憑證私鑰檔權限", FAIL, f"{certs.key_path}其他使用者讀得到。", f"chmod 600 {certs.key_path}"))
    return items


def run(config: Any, *, bound_host: str | None = None, has_token: bool = False, users: Any = None,
        superagent: Any = None, certs: Any = None) -> dict[str, Any]:
    """Every check, against the live configuration. Read-only."""
    items: list[dict[str, str]] = []
    config_path = _find_config_file(None)

    # --- 1. secrets written straight into the config file ----------------
    if config_path and os.path.exists(config_path):
        try:
            with open(config_path, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            text = ""
        hits = [match.group(1).lower() for match in INLINE_SECRET.finditer(text)]
        # *_env and *_file lines name a source, they do not hold the secret.
        real = [name for name in hits if not re.search(rf"{name}_(env|file)\s*=", text, re.IGNORECASE)]
        if real:
            items.append(_item(
                "config-inline-secret", "設定檔裡有明文機密", FAIL,
                f"設定檔{config_path}有{len(real)}個欄位直接寫著機密值（欄位名：{', '.join(sorted(set(real)))}）。"
                "設定檔常被複製、進版控、貼進工單，機密一起跟著走。",
                "模型金鑰到管理頁「模型」重新加入（加密保存）；其他機密改用token_file = \"~/.xharness/…\"，把值移到0600的檔案裡。",
            ))
        else:
            items.append(_item(
                "config-inline-secret", "設定檔裡沒有明文機密", PASS,
                "設定檔只指出機密放在哪個環境變數或檔案，沒有機密本身。", "",
            ))
        exposed = _group_or_world_readable(config_path)
        items.append(_item(
            "config-permissions", "設定檔權限", WARN if exposed else PASS,
            f"{config_path}目前{'同群組或其他使用者讀得到' if exposed else '只有你讀得到'}。",
            f"chmod 600 {config_path}" if exposed else "",
        ))
    else:
        items.append(_item(
            "config-inline-secret", "找不到設定檔", WARN,
            "目前以環境變數執行。環境變數會出現在docker inspect與/proc/<pid>/environ，任何一次env dump都會帶走。",
            "建立 ~/.xharness/config.toml，機密改走 *_file。",
        ))

    # --- 2. secrets in URLs ----------------------------------------------
    providers = {"(預設)": getattr(config, "provider", {}) or {}, **(getattr(config, "providers", {}) or {})}
    leaking = sorted({name for name, entry in providers.items() if SECRET_IN_URL.search(str(entry.get("base_url") or ""))})
    if leaking:
        items.append(_item(
            "secret-in-url", "模型端點網址裡帶著機密", FAIL,
            f"{'、'.join(leaking)}的base_url查詢字串含有金鑰參數。網址會留在反向代理的access log、錯誤訊息與瀏覽器歷史裡。",
            "把金鑰從網址拿掉，到管理頁「模型」的金鑰欄位填入，讓它只出現在請求標頭。",
        ))
    else:
        items.append(_item(
            "secret-in-url", "機密只走標頭不進網址", PASS,
            "模型端點網址沒有夾帶金鑰；xHarness一律把憑證放在Authorization標頭。", "",
        ))

    # --- 2b. where model keys come from -----------------------------------
    managed = getattr(config, "managed", set()) or set()
    from_env = sorted(name for name, entry in (getattr(config, "providers", {}) or {}).items()
                      if name not in managed and entry.get("api_key_env") and os.environ.get(str(entry["api_key_env"]))
                      and not any(os.path.isfile(path) for path in (os.environ.get(f"{entry['api_key_env']}_FILE") or "",
                                                                    os.path.join("/run/secrets", str(entry["api_key_env"]).lower()))))
    if from_env:
        items.append(_item(
            "model-keys", "模型金鑰放在環境變數", WARN,
            f"{'、'.join(from_env)}的金鑰取自環境變數。環境變數會出現在docker inspect、/proc/<pid>/environ與任何一次env dump。",
            "到管理頁「模型」重新加入這些模型（金鑰以AES-256-GCM加密保存），或把變數名稱加_FILE指向0600的金鑰檔。",
        ))
    else:
        items.append(_item(
            "model-keys", "模型金鑰加密或以檔案保存", PASS,
            f"網頁加入的{len(managed)}個模型金鑰加密保存；設定檔裡的模型沒有從環境變數取金鑰。", "",
        ))

    from .modelstore import store_path
    models_file = store_path()
    if os.path.exists(models_file) and _group_or_world_readable(models_file):
        items.append(_item(
            "model-file", "模型設定檔權限", WARN,
            f"{models_file}其他使用者讀得到。金鑰雖已加密，檔案仍應只有擁有者能讀。", f"chmod 600 {models_file}",
        ))

    from .mcpstore import store_path as mcp_store_path
    servers_file = mcp_store_path()
    if os.path.exists(servers_file) and _group_or_world_readable(servers_file):
        items.append(_item(
            "mcp-file", "外部工具設定檔權限", WARN,
            f"{servers_file}其他使用者讀得到。金鑰與登入權杖雖已加密，檔案仍應只有擁有者能讀。", f"chmod 600 {servers_file}",
        ))
    for name, row in (getattr(config, "mcp_servers", None) or {}).items():
        if isinstance(row, dict) and any(header.lower() in ("authorization", "x-api-key") for header in row.get("headers") or {}):
            items.append(_item(
                f"mcp-key-{name}", f"外部工具{name}的金鑰寫在設定檔", FAIL,
                "金鑰以明文寫在xharness.toml的headers裡。",
                "改到「外部工具」頁加入這台伺服器（金鑰加密保存），或用token_env搭配_FILE指向0600的金鑰檔。",
            ))

    # --- 3. account and token files ---------------------------------------
    path = users_file()
    if os.path.exists(path):
        exposed = _group_or_world_readable(path)
        items.append(_item(
            "users-file", "帳號檔權限", FAIL if exposed else PASS,
            f"{path} {'其他使用者讀得到，裡面是所有人的密碼雜湊' if exposed else '只有擁有者讀得到（0600）'}。",
            f"chmod 600 {path}" if exposed else "",
        ))
    for name, node in ((getattr(config, "fleet", {}) or {}).get("nodes", {}) or {}).items():
        if not isinstance(node, dict):
            continue
        if node.get("token") or node.get("token_value"):
            items.append(_item(
                f"node-token-{name}", f"節點{name}的token寫在設定檔", FAIL,
                "節點權杖直接寫在設定檔裡，等同把整台機器的操作權附在檔案上。",
                "改用token_file指向0600的檔案，或token_env。",
            ))
        token_file = node.get("token_file")
        if token_file:
            resolved = os.path.expanduser(str(token_file))
            exposed = _group_or_world_readable(resolved)
            if exposed is None:
                items.append(_item(
                    f"node-token-{name}", f"節點{name}的token檔不存在", FAIL,
                    f"設定指向{resolved}，但這個檔案讀不到，hub會連不上這個節點。",
                    "重新產生節點token並寫入該檔案（chmod 600）。",
                ))
            else:
                items.append(_item(
                    f"node-token-{name}", f"節點{name}的token檔權限", WARN if exposed else PASS,
                    f"{resolved} {'其他使用者讀得到' if exposed else '權限正確（0600）'}。",
                    f"chmod 600 {resolved}" if exposed else "",
                ))

    telegram = (getattr(config, "channels", {}) or {}).get("telegram") or {}
    if telegram:
        inline = bool(telegram.get("token"))
        items.append(_item(
            "telegram-token", "Telegram bot token來源", FAIL if inline else PASS,
            "token直接寫在設定檔裡。" if inline else "token來自檔案或環境變數，沒有進設定檔。",
            "改用token_file或token_env。" if inline else "",
        ))

    items += _channel_items()
    items += _superagent_items(superagent)

    # --- 4. network exposure ----------------------------------------------
    loopback = bound_host in (None, "127.0.0.1", "localhost", "::1", "[::1]")
    if loopback:
        items.append(_item(
            "binding", "服務只綁本機", PASS,
            "目前只在127.0.0.1上聽，網路上的其他機器連不到。", "",
        ))
    elif has_token:
        items.append(_item(
            "binding", "對外綁定且需要權杖", PASS,
            f"綁在{bound_host}，每個/api請求都要帶Bearer權杖。", "",
        ))
    else:
        items.append(_item(
            "binding", "對外綁定卻沒有權杖", FAIL,
            f"綁在{bound_host}而沒有設定權杖，同網段的任何人都能下任務。",
            "加上--token，或改綁127.0.0.1。",
        ))

    items += _tls_items(certs, loopback)

    # --- 5. identity, quota, sandbox ---------------------------------------
    enabled = bool(users and getattr(users, "enabled", False))
    items.append(_item(
        "identity", "使用者身分", PASS if enabled else WARN,
        "已啟用登入，每筆用量與稽核都歸得到人。" if enabled
        else "未啟用[auth]：所有人共用同一個權杖，稽核記錄記得到做了什麼，記不到是誰做的。",
        "" if enabled else "在設定檔加入[auth]，再用xharness users add建立帳號。",
    ))
    if enabled and getattr(users, "backend", "") == "ldap":
        ldap = (getattr(users, "settings", {}) or {}).get("ldap") or {}
        url = str(ldap.get("url") or "")
        secure = url.startswith("ldaps://")
        verify = bool(ldap.get("verify_certificate", True))
        items.append(_item(
            "ldap-tls", "LDAP連線加密", PASS if (secure and verify) else FAIL,
            ("以ldaps連線並驗證憑證。" if secure and verify
             else "密碼會以未加密或未驗證憑證的方式送到目錄伺服器，同網段可被側錄。"),
            "" if (secure and verify) else "改用ldaps://，並保持verify_certificate = true（自建CA請把根憑證裝進系統信任區）。",
        ))

    sandbox = str((getattr(config, "sandbox", {}) or {}).get("mode", "auto"))
    if in_container() and sandbox == "auto" and not shutil.which("bwrap"):
        items.append(_item(
            "sandbox", "指令沙箱", WARN,
            "在容器裡執行，容器內沒有bwrap，指令不再逐一圈住：碰不到主機的其他檔案與程式，"
            "但碰得到掛進來的資料目錄與工作目錄、容器連得到的網路，而且同一個容器裡的對話彼此看得到。",
            "要逐指令隔離，改用主機安裝並裝bwrap，設[sandbox] mode = \"require\"；"
            "容器裡設require會讓對話建不起來。",
        ))
    else:
        items.append(_item(
            "sandbox", "指令沙箱", {"require": PASS, "auto": WARN, "off": FAIL}.get(sandbox, WARN),
            {"require": "沒有沙箱後端就拒絕啟動，保證每個指令都被圈住。",
             "auto": "有後端就圈住，沒有後端會退回無沙箱執行——在未裝bwrap的機器上等於沒有隔離。",
             "off": "沙箱關閉，bash工具可以寫到工作目錄以外的任何地方。"}.get(sandbox, "設定值無法辨識。"),
            "" if sandbox == "require" else '在設定檔寫[sandbox] mode = "require"。',
        ))

    if (getattr(config, "board", None) or {}).get("enabled"):
        items.append(_item(
            "board-local", "共享任務板只在本機", PASS,
            "任務板存在專案資料夾的.xharness/board.db（權限0600），不經網路；紀錄的驗證指令照一般審批與沙箱執行。",
        ))

    if getattr(config, "desktop_control", False):
        asked = bool(getattr(config, "desktop_approval", True))
        items.append(_item(
            "desktop-approval", "操作桌面逐次核准", PASS if asked else WARN,
            "看畫面、點擊、輸入、按鍵每一次都要人按核准，自動模式也一樣；沒有人在就不做。" if asked
            else "desktop_approval = false：桌面操作改走一般審批策略，自動模式下會直接點擊與輸入，不再問人。",
            "" if asked else "把[tools] desktop_approval改回true（預設）。",
        ))

    # --- 6. weak defaults and data at rest ---------------------------------
    weak = [name for name, value in os.environ.items()
            if name.startswith("XHARNESS_") and value.strip().lower() in WEAK_VALUES]
    items.append(_item(
        "weak-values", "預設或弱權杖", FAIL if weak else PASS,
        f"環境變數{', '.join(weak)}的值是常見的預設字串，等同沒有保護。" if weak
        else "沒有偵測到預設或明顯過弱的權杖值。",
        "以python3 -c \"import secrets;print(secrets.token_urlsafe(32))\"重新產生。" if weak else "",
    ))

    for label, path in (("工作階段記錄", sessions_dir()), ("存取稽核記錄", audit_file()), ("資料目錄", harness_home())):
        exposed = _group_or_world_readable(path)
        if exposed is None:
            continue
        items.append(_item(
            f"perm-{os.path.basename(path) or 'home'}", f"{label}權限", WARN if exposed else PASS,
            f"{path} {'其他使用者讀得到，裡面是完整的對話內容' if exposed else '只有擁有者讀得到'}。",
            f"chmod -R go-rwx {path}" if exposed else "",
        ))

    items += _routing_items(config)

    counts = {state: sum(1 for item in items if item["state"] == state) for state in (PASS, WARN, FAIL)}
    return {
        "items": items,
        "summary": counts,
        "verdict": FAIL if counts[FAIL] else (WARN if counts[WARN] else PASS),
        "note": "本頁只檢查機密放在哪裡、誰讀得到，永遠不顯示機密內容。",
    }
