"""The SDK against a real `xharness acp` process and a stand-in model."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from xharness.sdk import XHarness, XHarnessError


@pytest.fixture
def place(tmp_path):
    requests = []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body["messages"])
            last = body["messages"][-1]
            if last["role"] == "tool":
                delta = {"content": "寫好了" if "wrote" in last["content"].lower() or "created" in last["content"].lower() else "沒有寫"}
            elif "slow" in str(last["content"]):
                time.sleep(3)
                delta = {"content": "late"}
            elif "write" in str(last["content"]):
                delta = {"content": "我來寫", "tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {
                    "name": "write", "arguments": json.dumps({"path": "a.txt", "content": "hi"})}}]}
            else:
                delta = {"content": "你好"}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for event in ({"choices": [{"delta": delta}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}],
                                                               "usage": {"prompt_tokens": 7, "completion_tokens": 2}}):
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
            except OSError:
                pass

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (tmp_path / "x.toml").write_text(f'default_provider = "m"\n[providers.m]\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\nmodel = "m"\n')
    yield tmp_path, requests
    server.shutdown()
    server.server_close()


def opened(tmp_path, **more):
    return XHarness(str(tmp_path), config=str(tmp_path / "x.toml"), home=str(tmp_path / "home"), **more)


def test_a_session_is_taken_up_by_a_later_program(place):
    tmp_path, requests = place
    heard = []
    with opened(tmp_path) as agent:
        first = agent.run("早安", on_text=heard.append)
    assert (first.text, first.stop_reason, first.usage, "".join(heard)) == ("你好", "end_turn", {"prompt_tokens": 7, "completion_tokens": 2}, "你好")
    with opened(tmp_path) as agent:
        second = agent.run("再說一次", session_id=first.session_id)
        with pytest.raises(XHarnessError, match="sessionId"):
            agent.run("x", session_id="no-such-session")
    assert second.text == "你好" and second.session_id == first.session_id
    assert [m["role"] for m in requests[-1]] == ["system", "user", "assistant", "user"]


@pytest.mark.parametrize("approve, wrote", [(None, False), (lambda ask: ask.startswith("write"), True), (lambda ask: 1 / 0, False)])
def test_changes_need_a_yes(place, approve, wrote):
    tmp_path, _ = place
    with opened(tmp_path, approve=approve) as agent:
        done = agent.run("write it")
    assert (tmp_path / "a.txt").exists() is wrote and done.text == ("寫好了" if wrote else "沒有寫")
    assert [c["status"] for c in done.tools] == ["completed" if wrote else "failed"]


def test_a_time_limit_stops_the_task_and_the_next_one_still_works(place):
    tmp_path, _ = place
    with opened(tmp_path) as agent:
        with pytest.raises(TimeoutError):
            agent.run("slow", timeout=0.5)
        assert agent.run("早安").text == "你好"


def test_a_harness_that_cannot_start_says_so(tmp_path):
    with pytest.raises(XHarnessError):
        XHarness(str(tmp_path), config=str(tmp_path / "missing.toml"))
