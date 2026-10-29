import pymysql
import os
from pathlib import Path
from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_ROOT / ".env")

user = os.getenv("MYSQL_USER", "root")
password = os.getenv("MYSQL_PASSWORD", "")
host = os.getenv("MYSQL_HOST", "localhost")

try:
    conn = pymysql.connect(host=host, user=user, password=password)
    cursor = conn.cursor()
    cursor.execute("CREATE DATABASE IF NOT EXISTS metaweb CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;")
    print("Database 'metaweb' created successfully.")
    conn.close()
except Exception as e:
    print(f"Error creating database: {e}")
