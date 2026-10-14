#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# Inspection API 使用独立 JDK
JAVA_ENV="/DATACENTER2/zhengying.xian/software/miniconda3/envs/robot-dog-java"

export JAVA_HOME="${JAVA_ENV}/lib/jvm"
export PATH="${JAVA_HOME}/bin:${PATH}"

if [[ ! -x "${JAVA_HOME}/bin/javac" ]]; then
    echo "[ERROR] JDK compiler not found: ${JAVA_HOME}/bin/javac"
    exit 1
fi
cd "${PROJECT_ROOT}/backend/inspection-api"
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi
./mvnw -pl inspection-main -am package -DskipTests
exec java -jar inspection-main/target/inspection-main-1.0.jar "$@"
