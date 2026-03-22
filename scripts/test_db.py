import asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from app.config import SQLALCHEMY_DATABASE_URI
from app.database import WorkerAgent
import sys

async def main():
    try:
        engine = create_async_engine(SQLALCHEMY_DATABASE_URI)
        async_session = sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        
        async with async_session() as session:
            result = await session.execute(select(WorkerAgent).where(WorkerAgent.name == 'Fusion L1 Helpdesk'))
            worker = result.scalar_one_or_none()
            if worker:
                print(f"Token URL: {worker.a2a_token_url}")
                print(f"User: {worker.a2a_user}")
                print(f"Password: {worker.a2a_password}")
                print(f"Scope: {worker.a2a_scope}")
                print(f"Auth Token: {worker.a2a_auth_token}")
                print(f"Discovery URL: {worker.a2a_discovery_url}")
                print(f"Auth Type: {worker.a2a_auth_type}")
            else:
                print("Worker not found")
        await engine.dispose()
    except Exception as e:
        print(f"Error: {e}")

asyncio.run(main())
