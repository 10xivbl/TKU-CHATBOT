import os
import time
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
from linebot.v3 import WebhookParser
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    ApiClient,
    ApiException,
    Configuration,
    MessagingApi,
    PushMessageRequest,
    ReplyMessageRequest,
    ShowLoadingAnimationRequest,
    TextMessage
)
from linebot.v3.webhooks import (
    MessageEvent,
    TextMessageContent
)

from config import GEMINI_API_KEY, LINE_CHANNEL_ACCESS_TOKEN, LINE_CHANNEL_SECRET

# fail fast, before loading the ~2GB model, instead of failing on the first real message
_missing = [k for k, v in {"LINE_CHANNEL_ACCESS_TOKEN": LINE_CHANNEL_ACCESS_TOKEN, "LINE_CHANNEL_SECRET": LINE_CHANNEL_SECRET,
                           "GEMINI_API_KEY": GEMINI_API_KEY}.items() if not v]
if _missing:
    raise SystemExit(f"Missing in .env: {', '.join(_missing)}")

from rag.graphrag import get_rag_response  # noqa: E402

app = FastAPI()

configuration = Configuration(access_token=LINE_CHANNEL_ACCESS_TOKEN)
parser = WebhookParser(channel_secret=LINE_CHANNEL_SECRET)

# process RAG and reply in the background
# plain def: FastAPI runs it in a threadpool so slow RAG calls don't block webhooks
def process_rag_and_reply(reply_token: str, user_id: str, user_message: str):
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        try:  # "typing" dots until the answer arrives, so users don't resend (each question costs 2-3 Gemini calls)
            line_bot_api.show_loading_animation(ShowLoadingAnimationRequest(chat_id=user_id, loading_seconds=60))  # LINE max
        except Exception as e:
            print(f"loading animation error: {e!r}", flush=True)

        t = time.monotonic()
        bot_response = get_rag_response(user_message)
        # local log only; the time shows answers near LINE's ~1 min reply-token limit (then push is used)
        print(f"Q: {user_message[:300]!r}\nA: {bot_response[:300]!r} ({time.monotonic() - t:.1f}s)", flush=True)
        messages = [TextMessage(text=bot_response)]
        # reply API is free and unlimited; push (counts against the monthly quota) only if the token expired
        try:
            line_bot_api.reply_message(ReplyMessageRequest(reply_token=reply_token, messages=messages))
            return
        except ApiException as e:
            if e.status != 400:  # only 400 means "token expired"; a 5xx may already have been delivered
                print(f"reply message error {e.status}, not pushing: {e.body}", flush=True)
                return
            print(f"reply token rejected, falling back to push: {e.body}", flush=True)
        except Exception as e:  # timeout / network: LINE may have delivered it, a push could duplicate it
            print(f"reply message error, not pushing: {e!r}", flush=True)
            return
        try:
            line_bot_api.push_message(PushMessageRequest(to=user_id, messages=messages))
        except Exception as e:
            print(f"push message error (answer lost): {e!r}", flush=True)

# health check (e.g. to test the ngrok tunnel)
@app.get("/")
async def health():
    return {"status": "ok"}

@app.post("/callback")
async def callback(request: Request, background_tasks: BackgroundTasks):
    signature = request.headers.get("X-Line-Signature", "")
    body = await request.body()
    body_str = body.decode("utf-8")

    try:
        events = parser.parse(body_str, signature)
    except InvalidSignatureError:
        raise HTTPException(status_code=400, detail="Invalid signature.")

    for event in events:
        # 1:1 chats only: in a group or room the bot would answer every message and use up the Gemini quota
        if isinstance(event, MessageEvent) and isinstance(event.message, TextMessageContent) \
                and event.source.type == "user":
            # ignore Gemini API call in the main thread, run it in the background
            background_tasks.add_task(process_rag_and_reply, event.reply_token, event.source.user_id,
                                      event.message.text)

    return "OK"

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=int(os.getenv("PORT", 8000)),
                reload=os.getenv("RELOAD") == "1")  # reload reloads the ~2GB model on any file change: opt-in only