"""Flask dashboard + JSON API for AgentPay."""

from __future__ import annotations

from typing import Any

from flask import Flask, jsonify, render_template, request

from .config import Settings, load_settings
from .service import AgentPayService, ServiceError


def create_app(settings: Settings | None = None, service: AgentPayService | None = None) -> Flask:
    app = Flask(__name__)
    settings = settings or load_settings()
    svc = service or AgentPayService(settings)
    app.config["AGENTPAY_SETTINGS"] = settings
    app.config["AGENTPAY_SERVICE"] = svc

    def ok(payload: dict[str, Any]):
        return jsonify({"ok": True, **payload})

    def fail(message: str, status: int = 400, **extra: Any):
        return jsonify({"ok": False, "error": {"message": message, **extra}}), status

    @app.errorhandler(ServiceError)
    def handle_service_error(exc: ServiceError):
        return jsonify({"ok": False, "error": exc.to_dict()}), 400

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        return ok({"service": "agentpay", "contract_id": settings.contract_id, "network": settings.network})

    @app.get("/api/state")
    def state():
        try:
            return ok(svc.state())
        except ServiceError:
            raise
        except Exception as exc:  # network / RPC failure -> readable error for the dashboard
            return fail(f"Could not read contract state: {exc}", 503)

    @app.post("/api/jobs")
    def create_job():
        body = request.get_json(silent=True) or {}
        result = svc.create_job(
            spec=body.get("spec", ""),
            amount_xlm=body.get("amount_xlm", ""),
            deadline_minutes=int(body.get("deadline_minutes", 60)),
            review_seconds=int(body.get("review_seconds", 60)),
            agent_public=body.get("agent_public") or None,
        )
        return ok(result.to_dict())

    @app.post("/api/jobs/<int:job_id>/deliver")
    def deliver(job_id: int):
        body = request.get_json(silent=True) or {}
        return ok(svc.deliver(job_id, body.get("note")).to_dict())

    @app.post("/api/jobs/<int:job_id>/approve")
    def approve(job_id: int):
        return ok(svc.approve(job_id).to_dict())

    @app.post("/api/jobs/<int:job_id>/dispute")
    def dispute(job_id: int):
        body = request.get_json(silent=True) or {}
        return ok(svc.dispute(job_id, body.get("reason")).to_dict())

    @app.post("/api/jobs/<int:job_id>/resolve")
    def resolve(job_id: int):
        body = request.get_json(silent=True) or {}
        if "release_to_agent" not in body:
            return fail("release_to_agent (boolean) is required")
        return ok(svc.resolve(job_id, bool(body["release_to_agent"])).to_dict())

    @app.post("/api/jobs/<int:job_id>/claim")
    def claim(job_id: int):
        return ok(svc.claim(job_id).to_dict())

    @app.post("/api/jobs/<int:job_id>/refund")
    def refund(job_id: int):
        return ok(svc.refund(job_id).to_dict())

    return app


def main() -> None:  # pragma: no cover - convenience entry point
    settings = load_settings()
    app = create_app(settings)
    app.run(host=settings.host, port=settings.port, debug=False)


if __name__ == "__main__":  # pragma: no cover
    main()
