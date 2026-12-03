FROM python:3.12-slim
WORKDIR /app
COPY agent/requirements.txt /app/agent/requirements.txt
RUN grep -v -E "^(pytest|pgserver)" /app/agent/requirements.txt > /tmp/req.txt && pip install --no-cache-dir -r /tmp/req.txt
COPY agent /app/agent
# 知识源文件（根目录）与可选古籍语料
COPY 伤寒论方剂整理.md 457-伤寒论.txt /app/
COPY corpus /app/corpus
# OWL 本体（/ontology 端点按 /app/ontology 查找）
COPY ontology /app/ontology
WORKDIR /app/agent
EXPOSE 8000
# 首次启动若知识库为空，会自动摄取（见 tcmagent/api.py lifespan）
CMD ["uvicorn", "tcmagent.api:app", "--host", "0.0.0.0", "--port", "8000"]
