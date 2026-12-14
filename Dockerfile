FROM python:3.11-slim

# Install Node.js 22.x (includes built-in node:sqlite)
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python services (Task 1 & Task 3)
COPY task1-knowledge-brain /app/task1-knowledge-brain
COPY task3-meeting-to-scope /app/task3-meeting-to-scope
RUN pip install --no-cache-dir -e /app/task1-knowledge-brain -e /app/task3-meeting-to-scope

# Install & build Next.js unified UI + Task 2 Inbox Agent
COPY task2-inbox-agent /app/task2-inbox-agent
WORKDIR /app/task2-inbox-agent
RUN npm ci && npm run build

WORKDIR /app
COPY run.py /app/run.py

ENV PORT=3000 \
    KB_API_PORT=8001 \
    SCOPE_API_PORT=8002 \
    KB_API_URL=http://127.0.0.1:8001 \
    SCOPE_API_URL=http://127.0.0.1:8002 \
    NODE_ENV=production

EXPOSE 3000

CMD ["python", "run.py", "--prod"]
