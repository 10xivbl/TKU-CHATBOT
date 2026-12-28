"""Fast checks for the LINE webhook in main.py: no model, no Gemini, no real LINE calls.

Run from the repo root:  python -m test_main
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import types

# fake keys (load_dotenv never overrides them) and an unreachable Neo4j: the test needs no .env and no database
for k in ("LINE_CHANNEL_ACCESS_TOKEN", "LINE_CHANNEL_SECRET", "GEMINI_API_KEY"):
    os.environ[k] = "test-" + k.lower()
os.environ["NEO4J_URI"] = "bolt://127.0.0.1:1"
fake = types.ModuleType("FlagEmbedding")
fake.BGEM3FlagModel = fake.FlagReranker = lambda *a, **k: None  # skip the ~2GB model
sys.modules["FlagEmbedding"] = fake

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

calls = []
reply_error = None
loading_fails = False


class FakeApi:
    def __init__(self, api_client):
        pass

    def show_loading_animation(self, req):
        if loading_fails:
            raise RuntimeError("loading animation down")
        calls.append(("loading", req.chat_id))

    def reply_message(self, req):
        if reply_error:
            raise reply_error
        calls.append(("reply", req.reply_token))

    def push_message(self, req):
        calls.append(("push", req.to))


main.MessagingApi = FakeApi
main.get_rag_response = lambda q: "answer"
client = TestClient(main.app)


def send(source, signature=None):
    body = json.dumps({"destination": "x", "events": [{
        "type": "message", "mode": "active", "timestamp": 0, "webhookEventId": "e",
        "deliveryContext": {"isRedelivery": False}, "replyToken": "tok", "source": source,
        "message": {"type": "text", "id": "1", "quoteToken": "q", "text": "hi"}}]})
    sig = signature or base64.b64encode(
        hmac.new(main.LINE_CHANNEL_SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode()
    return client.post("/callback", content=body, headers={"X-Line-Signature": sig}).status_code


assert send({"type": "user", "userId": "U1"}, signature="bad") == 400 and calls == []  # forged request: nothing sent

assert send({"type": "user", "userId": "U1"}) == 200 and calls == [("loading", "U1"), ("reply", "tok")]  # dots, reply, no push

calls.clear()
loading_fails = True  # the loading dots are optional: their failure must not stop the answer
assert send({"type": "user", "userId": "U1"}) == 200 and calls == [("reply", "tok")], calls
loading_fails = False

calls.clear()  # 1:1 chats only: group and room messages are ignored (no Gemini call, no reply)
assert send({"type": "group", "groupId": "G1", "userId": "U2"}) == 200
assert send({"type": "room", "roomId": "R1", "userId": "U3"}) == 200
assert calls == [], calls

reply_error = main.ApiException(status=400, reason="Invalid reply token")  # token expired: push to the user instead
calls.clear()
assert send({"type": "user", "userId": "U1"}) == 200 and calls == [("loading", "U1"), ("push", "U1")], calls

calls.clear()  # timeout or LINE 5xx: the reply may have arrived, so no push (no duplicate, no quota used)
for reply_error in (TimeoutError("read timed out"), main.ApiException(status=500)):
    assert send({"type": "user", "userId": "U1"}) == 200
assert calls == [("loading", "U1")] * 2, calls
print("main tests ok")
