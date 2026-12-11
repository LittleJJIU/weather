from sqlalchemy import Column, DateTime, Float, String, inspect, text
from sqlalchemy.dialects.mysql import DATETIME

from app.core.database import Base


class TrafficCongestionSample(Base):
    """Minute samples from the configured camera detector, keyed by UTC time."""

    __tablename__ = "traffic_congestion_samples"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    device_id = Column(String(50), primary_key=True)
    observed_at = Column(DateTime().with_variant(DATETIME(fsp=6), "mysql"), primary_key=True)
    score = Column(Float, nullable=False)
    profile = Column(String(64), nullable=False)
    policy = Column(String(64))


def ensure_congestion_sample_schema(bind):
    table = TrafficCongestionSample.__table__
    table.create(bind, checkfirst=True)
    with bind.begin() as connection:
        if "policy" not in {column["name"] for column in inspect(connection).get_columns(table.name)}:
            connection.execute(text("ALTER TABLE traffic_congestion_samples ADD COLUMN policy VARCHAR(64) NULL"))
