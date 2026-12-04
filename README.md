# Nexcell - Sistema de Gestión con IA 

Sistema integral de escritorio para la gestión de inventario, ventas y administración, potenciado por un agente de Inteligencia Artificial que procesa consultas en lenguaje natural en tiempo real. 

El ecosistema está dividido en una arquitectura de microservicios, separando la interfaz gráfica y persistencia relacional del procesamiento de lenguaje natural.

##  Tecnologías y Arquitectura

*   **Frontend y Core Backend:** Java (Swing)
*   **Persistencia y ORM:** JPA / Hibernate
*   **Base de Datos:** MySQL
*   **Microservicio IA:** Python, FastAPI, Uvicorn
*   **Modelo de Inferencia:** Groq API (LLMs)

##  Estructura del Proyecto

*   `/Nexcell-Escritorio`: Cliente nativo desarrollado en Java. Contiene la lógica de negocio, controladores, vistas e integración con la base de datos.
*   `/nexcell-ai-api`: Microservicio RESTful en Python que expone el endpoint HTTP (`/api/v1/chat`) para conectar el cliente de escritorio con el modelo de lenguaje de Groq.

##  Cómo ejecutar el proyecto

1.  **Base de Datos:** Asegúrate de tener MySQL corriendo localmente y crear la base de datos correspondiente (configurada en `META-INF/persistence.xml`).
2.  **Levantar la API de IA:** copiá `.env.example` a `.env`, completá `GROQ_API_KEY` y `DB_PASS`, y ejecutá:
    ```bash
    cd nexcell-ai-api
    docker compose up --build
    ```
    Sin Docker:
    ```bash
    cd nexcell-ai-api
    pip install -r requirements.txt
    uvicorn nexcell_ai.main:app --reload --env-file .env
    ```
    Tests: `pip install -r requirements-dev.txt` y luego `pytest`.
3.  **Iniciar el Sistema Principal:** Abre la carpeta `/Nexcell-Escritorio` en tu IDE (ej. IntelliJ IDEA), sincroniza las dependencias de Maven y ejecuta el archivo `Main.java`.
