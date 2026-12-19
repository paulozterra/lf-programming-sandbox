# CHG-1102: imagen de web (frontend) para el despliegue (paquete DEPLOY_HANDOFF_PACKAGE_V2).
# Plataforma declarada: linux/arm64 (perfil pilot/config/projects/sandbox.json, deploy.units).
#   docker buildx build --platform linux/arm64 -t web frontend
# next.config.ts exporta estático (output: "export"): la imagen solo sirve out/.
# El CI la construye en la plataforma del runner (amd64) y prueba su ruta de health (/).
# El sandbox no se despliega en la nube (regla 5): solo local.
# La compilación corre en la plataforma del constructor: la salida es HTML/JS estático.
FROM --platform=$BUILDPLATFORM node:22.21.1-bookworm-slim AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# Imagen final: nginx sin root en el puerto 8080. Trae curl para el health de ECS.
FROM nginxinc/nginx-unprivileged:1.29.3
LABEL lf.deploy.platform="linux/arm64"
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/out /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/ || exit 1
