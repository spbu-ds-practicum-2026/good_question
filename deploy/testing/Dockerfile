FROM python:3.12-slim
WORKDIR /opt/test
COPY services/catalog_service/requirements.txt catalog.txt
COPY services/gateway/requirements.txt gateway.txt
COPY services/order-payment/requirements.txt orders.txt
RUN pip install --no-cache-dir -r catalog.txt -r gateway.txt -r orders.txt 'pytest>=8.3,<9'
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace
ENTRYPOINT ["python", "-m", "pytest", "-p", "no:cacheprovider"]
