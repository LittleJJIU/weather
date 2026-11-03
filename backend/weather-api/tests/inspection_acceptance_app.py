"""Local-only optional acceptance server; reuses real auth/chat/settings routes.

Run on an unused loopback port with ACCESS_TOKEN_EXPIRE_MINUTES=1 to exercise
real short-lived JWTs without changing the running development server or .env.
Optional tool audit includes validated scope/counts only, never JWTs or text.
"""
import json
import os
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI
from app.api.v1 import auth, inspection_agent, settings
from app.services.inspection_agent import tool_registry

app = FastAPI()
app.include_router(auth.router, prefix='/api/v1/auth')
app.include_router(inspection_agent.router, prefix='/api/v1')
app.include_router(settings.router, prefix='/api/v1/settings')

audit_path = os.getenv('INSPECTION_ACCEPTANCE_AUDIT_PATH')
if audit_path:
    original = tool_registry.TOOLS['get_recent_alarms']

    def audited(context, arguments):
        result = original.handler(context, arguments)
        safe = {'user_id': context.user.id, 'scope': arguments,
                'success': result.get('success'), 'total': result.get('total'), 'source': result.get('source')}
        with open(audit_path, 'a', opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
            handle.write(json.dumps(safe, ensure_ascii=False) + '\n')
        return result

    tool_registry.TOOLS['get_recent_alarms'] = replace(original, handler=audited)
