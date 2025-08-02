from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
from sqlalchemy import ForeignKey
from sqlalchemy.orm import relationship
from passlib.context import CryptContext
import os

DB_URL = os.getenv("DATABASE_URL", "postgresql://krakles:fancypassword@localhost/humane_ai")

print("Connected to DB at:", DB_URL)

engine = create_engine(DB_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class HumanizeLog(Base):
    __tablename__ = "humanize_logs"

    id = Column(Integer, primary_key=True, index=True)
    input_text = Column(Text)
    humanized = Column(Text)
    tone = Column(String(100))
    audience = Column(String(100))                     
    mood = Column(String(100))
    persona = Column(String(100))
    timestamp = Column(DateTime, default=datetime.utcnow)
    user_id = Column(Integer, ForeignKey("users.id"))

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False)
    email = Column(String(100), unique=True, index=True)  
    full_name = Column(String(100))                        
    hashed_password = Column(String, nullable=True)


    logs = relationship("HumanizeLog", backref="user")

    def verify_password(self, password: str):
        return pwd_context.verify(password, self.hashed_password)
    
    @staticmethod
    def hash_password(password: str):
        return pwd_context.hash(password)

# Create tables
def init_db():
    Base.metadata.create_all(bind=engine)