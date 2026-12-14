# SSHPilot 运行镜像
#
#   docker build -t sshpilot .
#   docker run -d --name sshpilot -p 8081:8081 \
#     -e SSHPILOT_PASSWORD=改成你的口令 \
#     -v sshpilot-data:/app/data \
#     sshpilot
FROM python:3.12-slim

# 时区与中文环境：日志里的时间戳要看得懂
ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 先装依赖，利用 Docker 层缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 再拷代码
COPY run.py ./
COPY sshpilot/ ./sshpilot/
COPY web/ ./web/

# 数据目录（数据库 / 加密密钥 / 访问口令）挂卷持久化
RUN mkdir -p /app/data
VOLUME ["/app/data"]

# 默认监听所有网卡，端口对外
ENV SSHPILOT_HOST=0.0.0.0 \
    SSHPILOT_PORT=8081

EXPOSE 8081

# 非 root 运行；data 目录需要可写
RUN useradd -m -u 10001 sshpilot \
    && chown -R sshpilot:sshpilot /app
USER sshpilot

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,os; \
u='http://127.0.0.1:'+os.environ.get('SSHPILOT_PORT','8081')+'/'; \
urllib.request.urlopen(u, timeout=4)" || exit 1

CMD ["python", "run.py", "--no-browser"]
