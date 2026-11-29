FROM python:3.13-alpine
ARG APP_VERSION=dev
ARG APP_COLOR=gray
ENV APP_VERSION=${APP_VERSION} APP_COLOR=${APP_COLOR} PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir websockets==15.0.1
WORKDIR /app
COPY app.py .
USER 65534
EXPOSE 8080
CMD ["python", "app.py"]
