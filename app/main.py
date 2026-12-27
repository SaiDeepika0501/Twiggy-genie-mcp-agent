# from contextlib import asynccontextmanager
# from pathlib import Path
# from typing import Any

# from fastapi import Depends, FastAPI, Header, HTTPException
# from fastapi.responses import FileResponse, StreamingResponse
# from pydantic import BaseModel, Field



# from app.agent import run_genie_turn_stream
# from app.auth import (
#     authenticate_bearer_token,
#     create_eval_user,
#     create_user_with_token,
#     login_user,
# )
# from app.commerce import (
#     cancel_order_for_user,
#     create_order_preview_for_user,
#     place_order_from_confirmation,
#     track_order_for_user,
#     view_cart_for_user,
# )
# from app.db import seed_dataset
# from app.mcp_server import build_mcp_app,mcp



# @asynccontextmanager
# async def lifespan(app: FastAPI):
#     seed_dataset()
#     mcp_app = build_mcp_app()
#     app.mount("/mcp", mcp_app)
#     if hasattr(mcp, "session_manager") and hasattr(mcp.session_manager, "run"):
#         async with mcp.session_manager.run():
#             yield
#     else:
#         yield

# app = FastAPI(title="Twiggy Genie API & MCP", version="1.0.0", lifespan=lifespan)


# class SignupRequest(BaseModel):
#     name: str
#     email: str
#     password: str
#     city: str = "Bengaluru"
#     address: str | None = None
#     diet: str = "nonveg"
#     allergens: list[str] = Field(default_factory=list)
#     budget: float = 500.0


# class LoginRequest(BaseModel):
#     email: str
#     password: str


# class EvalTokenRequest(BaseModel):
#     diet: str = "nonveg"
#     allergens: list[str] = Field(default_factory=list)
#     city: str = "Bengaluru"
#     budget: float = 500.0


# class PlaceOrderRequest(BaseModel):
#     confirmation_id: str
#     confirm_high_value: bool = False


# class ChatTurn(BaseModel):
#     role: str
#     content: str


# class AgentChatRequest(BaseModel):
#     message: str
#     history: list[ChatTurn] = Field(default_factory=list)


# def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
#     user = authenticate_bearer_token(authorization)
#     if not user:
#         raise HTTPException(status_code=401, detail="Invalid or missing Bearer token.")
#     return user


# @app.get("/health")
# def health() -> dict[str, str]:
#     return {"status": "ok"}


# @app.post("/api/auth/signup")
# def signup(req: SignupRequest) -> dict[str, Any]:
#     return create_user_with_token(
#         name=req.name,
#         email=req.email,
#         password=req.password,
#         city=req.city,
#         address=req.address,
#         diet=req.diet,
#         allergens=req.allergens,
#         budget=req.budget,
#     )


# @app.post("/api/auth/login")
# def login(req: LoginRequest) -> dict[str, Any]:
#     user = login_user(req.email, req.password)
#     if not user:
#         raise HTTPException(status_code=401, detail="Invalid credentials.")
#     return user


# @app.post("/api/eval/token")
# def eval_token(req: EvalTokenRequest) -> dict[str, Any]:
#     created = create_eval_user(req.model_dump())
#     return {"token": created["token"], "user_id": created["user_id"]}


# @app.get("/api/me")
# def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
#     return user


# @app.get("/api/cart")
# def get_cart(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
#     return view_cart_for_user(user)


# @app.post("/api/orders/preview")
# def preview_order_endpoint(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
#     return create_order_preview_for_user(user)


# @app.post("/api/orders/place")
# def place_order_endpoint(
#     req: PlaceOrderRequest,
#     user: dict[str, Any] = Depends(get_current_user),
# ) -> dict[str, Any]:
#     return place_order_from_confirmation(
#         user=user,
#         confirmation_id=req.confirmation_id,
#         confirm_high_value=req.confirm_high_value,
#     )


# @app.get("/api/orders/{order_id}")
# def track_order_endpoint(
#     order_id: str,
#     user: dict[str, Any] = Depends(get_current_user),
# ) -> dict[str, Any]:
#     return track_order_for_user(user=user, order_id=order_id)


# @app.post("/api/orders/{order_id}/cancel")
# def cancel_order_endpoint(
#     order_id: str,
#     user: dict[str, Any] = Depends(get_current_user),
# ) -> dict[str, Any]:
#     return cancel_order_for_user(user=user, order_id=order_id)


# @app.post("/api/agent/chat/stream")
# def agent_chat_stream(
#     req: AgentChatRequest,
#     user: dict[str, Any] = Depends(get_current_user),
# ) -> StreamingResponse:
#     history_dicts = [t.model_dump() for t in req.history]
#     return StreamingResponse(
#         run_genie_turn_stream(user=user, message=req.message, history=history_dicts),
#         media_type="text/event-stream",
#     )


# # Mount MCP server at /mcp
# app.mount("/mcp", build_mcp_app())

# FRONTEND_PATH = Path(__file__).resolve().parent.parent / "frontend" / "index.html"


# @app.get("/")
# def serve_frontend():
#     if FRONTEND_PATH.exists():
#         return FileResponse(FRONTEND_PATH)
#     return {"message": "Twiggy Genie API running. See /docs or /mcp."}



from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent import run_genie_turn_stream
from app.auth import (
    authenticate_bearer_token,
    create_eval_user,
    create_user_with_token,
    login_user,
)
from app.commerce import (
    cancel_order_for_user,
    create_order_preview_for_user,
    place_order_from_confirmation,
    track_order_for_user,
    view_cart_for_user,
)
from app.db import seed_dataset
from app.mcp_server import build_mcp_app, mcp


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_dataset()
    mcp_app = build_mcp_app()
    app.mount("/mcp", mcp_app)
    if hasattr(mcp, "session_manager") and hasattr(mcp.session_manager, "run"):
        async with mcp.session_manager.run():
            yield
    else:
        yield


app = FastAPI(title="Twiggy Genie API & MCP", version="1.0.0", lifespan=lifespan)


class SignupRequest(BaseModel):
    name: str
    email: str
    password: str
    city: str = "Bengaluru"
    address: str | None = None
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    budget: float = 500.0


class LoginRequest(BaseModel):
    email: str
    password: str


class EvalTokenRequest(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: float = 500.0


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


class ChatTurn(BaseModel):
    role: str
    content: str


class AgentChatRequest(BaseModel):
    message: str
    history: list[ChatTurn] = Field(default_factory=list)


def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    user = authenticate_bearer_token(authorization)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or missing Bearer token.")
    return user


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/auth/signup")
def signup(req: SignupRequest) -> dict[str, Any]:
    return create_user_with_token(
        name=req.name,
        email=req.email,
        password=req.password,
        city=req.city,
        address=req.address,
        diet=req.diet,
        allergens=req.allergens,
        budget=req.budget,
    )


@app.post("/api/auth/login")
def login(req: LoginRequest) -> dict[str, Any]:
    user = login_user(req.email, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    return user


@app.post("/api/eval/token")
def eval_token(req: EvalTokenRequest) -> dict[str, Any]:
    created = create_eval_user(req.model_dump())
    return {"token": created["token"], "user_id": created["user_id"]}


@app.get("/api/me")
def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return user


@app.get("/api/cart")
def get_cart(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return view_cart_for_user(user)


@app.post("/api/orders/preview")
def preview_order_endpoint(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return create_order_preview_for_user(user)


@app.post("/api/orders/place")
def place_order_endpoint(
    req: PlaceOrderRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return place_order_from_confirmation(
        user=user,
        confirmation_id=req.confirmation_id,
        confirm_high_value=req.confirm_high_value,
    )


@app.get("/api/orders/{order_id}")
def track_order_endpoint(
    order_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return track_order_for_user(user=user, order_id=order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel_order_endpoint(
    order_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return cancel_order_for_user(user=user, order_id=order_id)


@app.post("/api/agent/chat/stream")
def agent_chat_stream(
    req: AgentChatRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    history_dicts = [t.model_dump() for t in req.history]
    return StreamingResponse(
        run_genie_turn_stream(user=user, message=req.message, history=history_dicts),
        media_type="text/event-stream",
    )


FRONTEND_PATH = Path(__file__).resolve().parent.parent / "frontend" / "index.html"


@app.get("/")
def serve_frontend():
    if FRONTEND_PATH.exists():
        return FileResponse(FRONTEND_PATH)
    return {"message": "Twiggy Genie API running. See /docs or /mcp."}