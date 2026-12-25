"""
MiroFish Backend - Flask应用工厂
"""

import os
import warnings

# 抑制 multiprocessing resource_tracker 的警告（来自第三方库如 transformers）
# 需要在所有其他导入之前设置
warnings.filterwarnings("ignore", message=".*resource_tracker.*")

from flask import Flask, request
from flask_cors import CORS

from .config import Config
from .utils.logger import setup_logger, get_logger


_DEV_CORS_ORIGINS = [r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"]


def _cors_origins():
    raw = os.environ.get("CORS_ORIGINS", "").strip()
    if raw.lower() == "none":
        return None
    if raw:
        origins = [o.strip() for o in raw.split(",") if o.strip()]
        return origins[0] if origins == ["*"] else origins
    return None if Config.is_production() else _DEV_CORS_ORIGINS


def _prune_run_indexes():
    """[run-index] At startup, in the background: delete cached run indexes whose run folder is gone."""
    import threading

    def work():
        from .api.runs import runs_root
        from .services.run_index import store
        store.maybe_prune(runs_root(), force=True)
    threading.Thread(target=work, name="run-index-prune", daemon=True).start()


def create_app(config_class=Config):
    """Flask应用工厂函数"""
    app = Flask(__name__)
    app.config.from_object(config_class)
    
    # 设置JSON编码：确保中文直接显示（而不是 \uXXXX 格式）
    # Flask >= 2.3 使用 app.json.ensure_ascii，旧版本使用 JSON_AS_ASCII 配置
    if hasattr(app, 'json') and hasattr(app.json, 'ensure_ascii'):
        app.json.ensure_ascii = False
    
    # 设置日志
    logger = setup_logger('mirofish')
    
    # 只在 reloader 子进程中打印启动信息（避免 debug 模式下打印两次）
    is_reloader_process = os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
    debug_mode = app.config.get('DEBUG', False)
    should_log_startup = not debug_mode or is_reloader_process
    
    if should_log_startup:
        logger.info("=" * 50)
        logger.info("MiroFish Backend 启动中...")
        logger.info("=" * 50)
    
    # Production safety: refuse an open or misconfigured production start (token, CORS, SECRET_KEY).
    production_errors = Config.production_errors()
    if production_errors:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(production_errors))

    # CORS: explicit CORS_ORIGINS (comma-separated, or "none"); otherwise loopback origins in
    # development and no cross-origin access in production.
    origins_val = _cors_origins()
    if origins_val:
        CORS(app, resources={r"/api/*": {"origins": origins_val}})
    
    # 注册模拟进程清理函数（确保服务器关闭时终止所有模拟进程）
    from .services.simulation_runner import SimulationRunner
    SimulationRunner.register_cleanup()
    if should_log_startup:
        logger.info("已注册模拟进程清理函数")

    # Durable job queue (app/jobs): the app that queued jobs are replayed against. Its worker threads start at the
    # end of create_app, once every route exists.
    from . import jobs
    jobs.init_app(app)

    # 注册生产级中间件（API 鉴权、限流、请求追踪ID、安全响应头、/ready 与 /metrics 探针）
    from .utils.production import install_production_middleware
    install_production_middleware(app)
    
    # 请求日志中间件（生产环境不记录请求体：可能含客户数据或凭据）
    log_bodies = not Config.is_production()

    @app.before_request
    def log_request():
        logger = get_logger('mirofish.request')
        logger.debug(f"请求: {request.method} {request.path}")
        if log_bodies and not request.path.startswith(('/api/workflows', '/api/setup', '/api/workspace/')) and request.content_type and 'json' in request.content_type:
            body = request.get_json(silent=True)
            if request.path == '/api/simulation/website-test' and isinstance(body, dict):
                body = {**body, 'spec': {**(body.get('spec') or {}), 'test_data': '[redacted]'}} if isinstance(body.get('spec'), dict) else body
            logger.debug(f"请求体: {body}")
    
    @app.after_request
    def log_response(response):
        logger = get_logger('mirofish.request')
        logger.debug(f"响应: {response.status_code}")
        return response
    
    # 注册蓝图
    from .api import graph_bp, simulation_bp, report_bp
    app.register_blueprint(graph_bp, url_prefix='/api/graph')
    app.register_blueprint(simulation_bp, url_prefix='/api/simulation')
    app.register_blueprint(report_bp, url_prefix='/api/report')
    from .api.setup import setup_bp
    app.register_blueprint(setup_bp)
    from .api.workflows import workflows_bp
    app.register_blueprint(workflows_bp)
    from .api.runs import runs_bp
    app.register_blueprint(runs_bp)
    from .api.workspace_chat import workspace_chat_bp
    app.register_blueprint(workspace_chat_bp)
    from .api.chat_agent import chat_agent_bp
    app.register_blueprint(chat_agent_bp)
    from .api.chat_autopilot import chat_autopilot_bp
    app.register_blueprint(chat_autopilot_bp)
    from . import jobs as _jobs
    from .services.chat_agent import autopilot as _autopilot
    _jobs.register_handler("autopilot", _autopilot.handle_job)
    from .api.workspace_projects import workspace_projects_bp
    app.register_blueprint(workspace_projects_bp)
    from .api.workspace_skills import workspace_skills_bp
    app.register_blueprint(workspace_skills_bp)
    from .api.workspace_settings import workspace_settings_bp
    app.register_blueprint(workspace_settings_bp)
    from .api.workspace_connectors import workspace_connectors_bp
    app.register_blueprint(workspace_connectors_bp)
    from .api.workspace_browser import browser_support_bp, workspace_browser_bp
    app.register_blueprint(workspace_browser_bp)
    app.register_blueprint(browser_support_bp)
    from .api.accounts import accounts_bp
    app.register_blueprint(accounts_bp)
    from .api.workspace_data import workspace_data_bp
    app.register_blueprint(workspace_data_bp)
    from .api.jobs import jobs_bp
    app.register_blueprint(jobs_bp)
    from .api.abtest import abtest_bp
    app.register_blueprint(abtest_bp)
    from .api.run_index import run_index_bp      # [run-index] results, queries, search and graph per saved run
    app.register_blueprint(run_index_bp)
    _prune_run_indexes()                          # [run-index] drop the cached index of runs deleted while stopped

    # Team mode fails at start, not at the first sign-in, when its password hasher or database is missing.
    from . import auth
    if auth.accounts_enabled():
        auth._hasher()
        from .db import get_db
        get_db()
        auth.prepare_bootstrap()      # the first owner needs a one-time code (see docs/ACCOUNTS.md)
    
    # 健康检查
    @app.route('/health')
    def health():
        return {'status': 'ok', 'service': 'MiroFish Backend', 'workflows': 1}
    
    # Settle jobs a dead process left behind (requeue, or ask for approval when they had made model calls), then start
    # this process's worker threads. A queue worker process (MM_JOB_ROLE=worker, python -m app.jobs.worker) runs its
    # own runner and must not touch the server's tasks.
    jobs.start_for_app(app)

    # Tasks left pending/processing by a previous process can never finish: mark them failed
    # (rows behind an active queue job are left to the queue).
    if os.environ.get("MM_JOB_ROLE") != "worker":
        from .models.task import TaskManager
        TaskManager().recover_interrupted_tasks()
        # Autopilot plans that were running continue from their saved state (the ticker watches their tool jobs).
        if not (app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true"):
            _autopilot.resume_on_start()

    if should_log_startup:
        logger.info("MiroFish Backend 启动完成")
    
    return app

