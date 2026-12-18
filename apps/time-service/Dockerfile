# CHG-1102: imagen de time-service para el despliegue (paquete DEPLOY_HANDOFF_PACKAGE_V2).
# Plataforma declarada: linux/arm64 (perfil pilot/config/projects/sandbox.json, deploy.units).
#   docker buildx build --platform linux/arm64 -t time-service apps/time-service
# El CI la construye en la plataforma del runner (amd64) y prueba su ruta de health.
# El sandbox no se despliega en la nube (regla 5): solo local.
# La compilación corre en la plataforma del constructor: el .jar no depende de la CPU.
FROM --platform=$BUILDPLATFORM maven:3.9.11-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B -q -DskipTests package \
    && cp target/time-service-*.jar /src/app.jar

# Imagen final: solo el JRE y el .jar, sin root. Trae curl para el health de ECS.
FROM eclipse-temurin:21.0.9_10-jre
LABEL lf.deploy.platform="linux/arm64"
WORKDIR /app
COPY --from=build /src/app.jar /app/app.jar
USER 1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health || exit 1
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "/app/app.jar"]
