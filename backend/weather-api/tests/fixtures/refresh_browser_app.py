"""Isolated HTTPS acceptance fixture. Requires newly owned temporary paths from runner."""
import os
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.api.v1 import auth, inspection_agent
from app.core.database import get_db
from app.core.security import get_password_hash
from app.models.models import User, RefreshSession, RefreshCredential
from app.models.inspection import INSPECTION_TABLES
from app.services.inspection_agent.memory.chroma_memory import DisabledArchive
from tests.fixtures.inspection_memory_fixtures import make_memory_store

folder = Path(os.environ['REFRESH_BROWSER_TEST_DIR'])
engine = create_engine('sqlite:///' + str(folder / 'test.sqlite'), connect_args={'check_same_thread': False})
for table in (User.__table__, RefreshSession.__table__, RefreshCredential.__table__, *INSPECTION_TABLES):
    table.create(engine)
sessions = sessionmaker(bind=engine)
with sessions() as db:
    for name in ('a', 'b'):
        db.add(User(username=name, hashed_password=get_password_hash(os.environ['REFRESH_BROWSER_TEST_PASSWORD'])))
    db.commit()
app = FastAPI()
app.include_router(auth.router, prefix='/api/v1/auth')
app.include_router(inspection_agent.router, prefix='/api/v1')
def database():
    with sessions() as db: yield db
app.dependency_overrides[get_db] = database
memory_store = make_memory_store()
app.dependency_overrides[inspection_agent.get_memory_store] = lambda: memory_store
app.dependency_overrides[inspection_agent.get_archive_store] = lambda: DisabledArchive()
inspection_agent.run_agent = lambda messages, request_id, user, token: ('测试回复', 'test-model')

@app.get('/')
def page():
    return HTMLResponse('<script src="/bundle.js"></script>')

@app.get('/bundle.js')
def bundle():
    return FileResponse(folder / 'bundle.js', media_type='application/javascript')

# A signed, already expired access token for the currently authenticated session.
# Only the isolated fixture exposes this clock shortcut.
from datetime import timedelta
from fastapi import Depends
from jose import jwt
from app.core.security import create_access_token, SECRET_KEY, ALGORITHM

@app.post('/test/expired-access')
def expired_access(user=Depends(auth.get_current_user), token=Depends(auth.oauth2_scheme)):
    claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    return {'access_token': create_access_token({'username': user.username, 'sid': claims['sid']}, timedelta(seconds=-1))}
