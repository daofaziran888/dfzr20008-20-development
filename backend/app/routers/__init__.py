"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import business, health_check_import, resource

# 院外报告收件含 /api/health-check-import/receipts 这类固定路径，
# 必须在 /api/{module}/{entry_id} 之前注册，否则会被资源路由当作 entry_id 截走。
ROUTERS = [health_check_import, resource, business]
