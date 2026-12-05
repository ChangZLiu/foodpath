# One image, two runtimes (design 5.5): Lambda via the Lambda Web Adapter (response streaming), ECS as a plain server.
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.0 /lambda-adapter /opt/extensions/lambda-adapter
ENV AWS_LWA_INVOKE_MODE=response_stream PORT=8080 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir --progress-bar off -r requirements.txt
COPY foodpath/ ./foodpath/
# the meal-photo model (scripts/export_clip.py): CLIP ViT-B/32 image encoder, int8, read by core/meals/photo.py
COPY models/ ./models/
USER 1000
CMD ["uvicorn", "--factory", "foodpath.app.api:create_app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
