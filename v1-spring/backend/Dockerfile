FROM eclipse-temurin:17-jdk AS build
WORKDIR /src
COPY . .
RUN ./mvnw -q -DskipTests package

FROM eclipse-temurin:17-jre
COPY --from=build /src/target/gpuslot-*.jar /app.jar
ENTRYPOINT ["java", "-jar", "/app.jar"]
