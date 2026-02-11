from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from datetime import datetime, UTC

Base = declarative_base()

class Account(Base):
    __tablename__ = 'accounts'

    phone = Column(String, primary_key=True)
    status = Column(String, default='active') # active, restricted, banned
    error_message = Column(String)
    last_used = Column(DateTime)

class UserProgress(Base):
    __tablename__ = 'user_progress'

    id = Column(Integer, primary_key=True)
    user_id = Column(String, unique=True, index=True)
    username = Column(String, index=True)
    step = Column(Integer, default=0)
    account_phone = Column(String, ForeignKey('accounts.phone'), nullable=True)
    status = Column(String, default='pending') # pending, in_progress, replied, completed, failed
    last_updated = Column(DateTime, default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC))

def get_engine(db_path):
    return create_engine(f'sqlite:///{db_path}')

def init_db(db_path):
    engine = get_engine(db_path)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)
