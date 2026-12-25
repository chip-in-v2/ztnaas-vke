FROM smallstep/step-cli:0.28.4 AS step-cli

FROM python:3.13-slim

COPY --from=step-cli /usr/local/bin/step /usr/local/bin/step
WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

USER 65532:65532
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
