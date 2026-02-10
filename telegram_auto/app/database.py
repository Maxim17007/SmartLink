from sqlalchemy import create_engine, Column, Integer, String, DateTime
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import datetime

Base = declarative_base()

class UserProgress(Base):
    __tablename__ = 'user_progress'

    id = Column(Integer, primary_key=True)
    user_id = Column(String, unique=True, index=True)
    username = Column(String)
    step = Column(Integer, default=0) # 0: not started, 1: sent msg 1, 2: sent msg 2, 3: sent msg 3 (done)
    last_updated = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

def get_engine(db_path):
    return create_engine(f'sqlite:///{db_path}')

def init_db(db_path):
    engine = get_engine(db_path)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)
