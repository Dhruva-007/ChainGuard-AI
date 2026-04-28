"""
ChainGuard AI — FastAPI Application Entry Point
------------------------------------------------
Responsibilities
  • Create and configure the FastAPI application instance.
  • Register CORS middleware.
  • Mount all six API routers.
  • Expose the WebSocket hub (/ws/{client_id}).
  • Seed Firestore and initialise all services on startup.
  • Provide a simple health/root endpoint.
  • Emit a startup log message.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from config import settings

# --------------------------------------------------------------------------- #
# Logging                                                                       #
# --------------------------------------------------------------------------- #

logging.basicConfig(
    level=logging.DEBUG if settings.is_development else logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s — %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
logger = logging.getLogger("chainguard")

# --------------------------------------------------------------------------- #
# Router imports                                                                #
# --------------------------------------------------------------------------- #

from routes.health import router as health_router               # type: ignore[import]
from routes.disruptions import router as disruptions_router     # type: ignore[import]
from routes.shipments import router as shipments_router         # type: ignore[import]
from routes.cascade import router as cascade_router             # type: ignore[import]
from routes.assistant import router as assistant_router         # type: ignore[import]
from routes.translation import router as translation_router     # type: ignore[import]
from routes.fragility import router as fragility_router         # type: ignore[import]


# --------------------------------------------------------------------------- #
# WebSocket — Connection Manager                                                #
# --------------------------------------------------------------------------- #

class ConnectionManager:
    """
    Manages active WebSocket connections keyed by client_id.

    Attributes
    ----------
    active_connections : Dict[str, WebSocket]
        Maps client_id → WebSocket.
    """

    def __init__(self) -> None:
        self.active_connections: Dict[str, WebSocket] = {}

    async def connect(self, client_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections[client_id] = websocket
        logger.info(
            "WebSocket CONNECTED  — client_id=%s  total=%d",
            client_id, len(self.active_connections),
        )

    def disconnect(self, client_id: str) -> None:
        removed = self.active_connections.pop(client_id, None)
        if removed is not None:
            logger.info(
                "WebSocket DISCONNECTED — client_id=%s  total=%d",
                client_id, len(self.active_connections),
            )

    async def broadcast(self, message: Dict[str, Any]) -> None:
        """Send *message* to every connected client."""
        payload = json.dumps(message, default=str)
        dead: list[str] = []
        for client_id, ws in self.active_connections.items():
            try:
                await ws.send_text(payload)
            except Exception:  # noqa: BLE001
                dead.append(client_id)
        for client_id in dead:
            self.disconnect(client_id)

    async def send_personal_message(
        self, client_id: str, message: Dict[str, Any]
    ) -> bool:
        """Send *message* to a single client. Returns True on success."""
        ws = self.active_connections.get(client_id)
        if ws is None:
            return False
        try:
            await ws.send_text(json.dumps(message, default=str))
            return True
        except Exception:  # noqa: BLE001
            self.disconnect(client_id)
            return False


connection_manager = ConnectionManager()


# --------------------------------------------------------------------------- #
# Lifespan — startup / shutdown                                                 #
# --------------------------------------------------------------------------- #

@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[type-arg]
    """Startup initialisation and graceful shutdown."""
    logger.info("=" * 60)
    logger.info("ChainGuard AI Backend Started")
    logger.info("Environment : %s", settings.ENVIRONMENT)
    logger.info("Gemini model: %s", settings.GEMINI_MODEL)
    logger.info("CORS origins: %s", settings.cors_origins_list)
    logger.info("=" * 60)

    # ── Seed data ────────────────────────────────────────────────────────
    try:
        from services.firestore_service import db  # type: ignore[import]

        seed_result = await db.load_seed_data()
        logger.info("Seed data: %s", seed_result)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Seed data load failed (%s) — continuing.", exc)

    # ── Cascade engine ───────────────────────────────────────────────────
    try:
        from services.cascade_engine import cascade_engine  # type: ignore[import]

        await cascade_engine.initialize()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cascade engine init failed (%s) — will retry on first use.", exc)

    # ── Anomaly engine ───────────────────────────────────────────────────
    try:
        from services.anomaly_service import anomaly_service  # type: ignore[import]

        await anomaly_service.initialize()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Anomaly engine init failed (%s) — will retry on first use.", exc)

    # ── News service ─────────────────────────────────────────────────────
    try:
        from services.news_service import news_service  # type: ignore[import]

        # Register WebSocket broadcast as a disruption callback
        news_service.register_disruption_callback(connection_manager.broadcast)
        
        if settings.ENABLE_NEWS_SCHEDULER:
            news_service.start_scheduler()
        else:
            logger.info("News scheduler is DISABLED by configuration.")
    except Exception as exc:  # noqa: BLE001
        logger.warning("News scheduler start failed (%s).", exc)

    yield  # ← application runs here

    # ── Shutdown ─────────────────────────────────────────────────────────
    logger.info("ChainGuard AI Backend shutting down …")
    try:
        from services.news_service import news_service as _ns  # type: ignore[import]
        from services.gemini_service import gemini_service  # type: ignore[import]

        _ns.stop_scheduler()
        # Close all open chat sessions
        for client_id in list(connection_manager.active_connections.keys()):
            gemini_service.close_session(client_id)
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# Application factory                                                           #
# --------------------------------------------------------------------------- #

def create_application() -> FastAPI:
    application = FastAPI(
        title="ChainGuard AI API",
        version="1.0.0",
        description=(
            "Supply chain disruption intelligence platform powered by "
            "Google Cloud AI and Gemini."
        ),
        contact={"name": "ChainGuard AI Team"},
        lifespan=lifespan,
    )

    from routes.graph import router as graph_router

    # ── CORS ─────────────────────────────────────────────────────────────
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Routers ──────────────────────────────────────────────────────────
    application.include_router(health_router)
    application.include_router(disruptions_router)
    application.include_router(shipments_router)
    application.include_router(cascade_router)
    application.include_router(assistant_router)
    application.include_router(translation_router)
    application.include_router(graph_router)
    application.include_router(fragility_router)

    return application

app = create_application()


# --------------------------------------------------------------------------- #
# Root endpoint                                                                 #
# --------------------------------------------------------------------------- #

@app.get("/", tags=["Root"], summary="Service identity probe")
async def root() -> Dict[str, str]:
    """Confirm the API is reachable."""
    return {"status": "online", "service": "ChainGuard AI"}


# --------------------------------------------------------------------------- #
# WebSocket endpoint                                                            #
# --------------------------------------------------------------------------- #

@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str) -> None:
    """
    Persistent WebSocket connection for real-time push updates.

    Protocol
    --------
    * On connect   → ACK frame with active connection count.
    * ``ping``     → ``pong`` response.
    * ``broadcast``→ fan-out to all peers.
    * Other        → echo back to sender.
    * On disconnect→ notify remaining peers; close Gemini chat session.
    """
    await connection_manager.connect(client_id, websocket)
    await connection_manager.send_personal_message(
        client_id,
        {
            "type":               "connection_ack",
            "client_id":          client_id,
            "message":            "Connected to ChainGuard AI real-time feed.",
            "active_connections": len(connection_manager.active_connections),
        },
    )

    try:
        while True:
            raw = await websocket.receive_text()

            try:
                data: Dict[str, Any] = json.loads(raw)
            except json.JSONDecodeError:
                await connection_manager.send_personal_message(
                    client_id,
                    {"type": "error", "message": "Invalid JSON payload."},
                )
                continue

            msg_type: str = data.get("type", "unknown")
            logger.debug(
                "WS message — client_id=%s  type=%s", client_id, msg_type
            )

            if msg_type == "ping":
                await connection_manager.send_personal_message(
                    client_id, {"type": "pong", "client_id": client_id}
                )
            elif msg_type == "broadcast":
                await connection_manager.broadcast(
                    {
                        "type":    "broadcast",
                        "from":    client_id,
                        "payload": data.get("payload", {}),
                    }
                )
            else:
                await connection_manager.send_personal_message(
                    client_id, {"type": "echo", "received": data}
                )

    except WebSocketDisconnect:
        connection_manager.disconnect(client_id)

        # Clean up Gemini chat session
        try:
            from services.gemini_service import gemini_service  # type: ignore[import]

            gemini_service.close_session(client_id)
        except Exception:  # noqa: BLE001
            pass

        await connection_manager.broadcast(
            {
                "type":               "peer_disconnected",
                "client_id":          client_id,
                "active_connections": len(connection_manager.active_connections),
            }
        )


# --------------------------------------------------------------------------- #
# Dev-server entry point                                                        #
# --------------------------------------------------------------------------- #

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.is_development,
        log_level="debug" if settings.is_development else "info",
    )