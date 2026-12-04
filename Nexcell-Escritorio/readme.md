# Guía de instalación de Nexcell

Esta guía explica, paso a paso, cómo instalar y ejecutar **Nexcell** en tu computadora.

---

## 1. Requisitos previos

Instalá lo siguiente antes de empezar:

| Programa | Versión recomendada | Para qué se usa |
|---|---|---|
| JDK (Java Development Kit) | 17 o superior | Compilar y ejecutar el programa |
| MySQL Server | 8.0 o superior | Base de datos |
| MySQL Workbench (opcional) | Última | Ejecutar scripts SQL de forma visual |
| IntelliJ IDEA (o similar) | Community | Abrir y ejecutar el proyecto |
| Git | Última | Descargar el proyecto |

Para verificar que Java quedó instalado, abrí una terminal y ejecutá:

```bash
java -version
```

---

## 2. Descargar el proyecto

```bash
git clone https://github.com/agustinrgomezz/Sistema-Gestion-Nexcell.git
```

Luego abrí la carpeta `Nexcell-Escritorio` con tu IDE (en IntelliJ: *File > Open* y elegí la carpeta).

---

## 3. Dependencias (Maven)

Al abrir el proyecto, esperá unos segundos a que Maven descargue las dependencias definidas en el `pom.xml`:

- MySQL Connector/J 8.3.0
- Hibernate Core 6.4.4
- FlatLaf 3.4.1 (aspecto visual)
- iText 5.5.13.3 (generación de PDF)
- JFreeChart 1.5.3 (gráficos estadísticos)
- Apache POI 5.2.3 (exportación a Excel .xlsx)

Si no se descargan solas, hacé clic derecho sobre `pom.xml` > *Maven* > *Reload project*. Se necesita conexión a internet.

---

## 4. Crear la base de datos

1. Asegurate de que el servidor MySQL esté en ejecución.
2. Conectate a MySQL (con Workbench o desde la consola) y creá una base de datos vacía:

```sql
CREATE DATABASE nexcell_db;
```

No hace falta crear tablas a mano: Hibernate las genera automáticamente.

---

## 5. Instalar los procedimientos almacenados

El sistema usa 9 procedimientos almacenados para registrar ventas y generar reportes. Están en `nexcell-ai-api/procedimientos.sql`.

Desde MySQL Workbench: *File > Open SQL Script*, elegí el archivo, seleccioná `nexcell_db` como base activa y ejecutalo completo.

Desde CMD, en la raíz del repositorio:

```bat
"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -h 127.0.0.1 -P 3307 -u root -p nexcell_db -e "source nexcell-ai-api/procedimientos.sql"
```

Para verificarlo: `SHOW PROCEDURE STATUS WHERE Db = 'nexcell_db';`

---

## 6. Configurar la conexión

1. Entrá a la carpeta `src/main/resources/META-INF`.
2. Copiá el archivo `persistence.example.xml` y renombrá la copia como `persistence.xml`.
3. Abrí `persistence.xml` y ajustá estas propiedades con tus datos:

```xml
<property name="jakarta.persistence.jdbc.url"
          value="jdbc:mysql://localhost:3306/nexcell_db?serverTimezone=UTC"/>
<property name="jakarta.persistence.jdbc.user" value="TU_USUARIO"/>
<property name="jakarta.persistence.jdbc.password" value="TU_CONTRASEÑA"/>
```

**Importante:**

- **Puerto:** MySQL usa por defecto el `3306`. Si tu instalación usa otro (por ejemplo `3307`), modificalo en la URL.
- **Nombre de la base:** debe coincidir con la que creaste (`nexcell_db`).
- **Contraseña:** usá tu propia contraseña de MySQL. Nunca subas tu `persistence.xml` con credenciales reales a GitHub.

---

## 7. Primera ejecución (carga de datos de prueba)

1. En `persistence.xml`, verificá que `hibernate.hbm2ddl.auto` esté en `update`. No uses `create`: **borra todos los datos** en cada inicio.
2. Ejecutá la clase `Main`.
3. Hibernate crea las tablas que falten y, si están vacías, se cargan los datos de prueba.

---

## 8. Iniciar sesión

Podés ingresar con las cuentas de prueba (la contraseña de todas es `123`):

| Rol | Usuario | Permisos |
|---|---|---|
| Vendedor | `pedro` | Solo accede a su propio historial de ventas |
| Gerente | `ana` | Acceso de gerencia |
| Administrador | `juan` | Acceso completo |

---

## 9. Configuración de backups

El módulo de backup (disponible para el Administrador) genera, programa y restaura copias de la base. Requiere Windows y las herramientas `mysqldump.exe` y `mysql.exe`.

### Variables de entorno

La contraseña no se escribe en el código. Definila en CMD y reiniciá el IDE:

```bat
setx NEXCELL_DB_PASS "tu_contraseña"
```

Para avisar las ventas a n8n (opcional):

```bat
setx NEXCELL_N8N_WEBHOOK_URL "http://127.0.0.1:5678/webhook/TU_ID"
```

Si tu MySQL no usa el puerto `3307`, o está instalado en otra carpeta, ajustá el puerto y las rutas en `BackupController.java`.

### Cómo se usa

| Acción | Cómo funciona |
|---|---|
| **Generar backup manual** | Elegís dónde guardar el archivo `.sql` y se genera al instante. El nombre sugerido incluye fecha y hora. |
| **Programar backup** | Elegís día, mes, año, hora y minutos (debe ser a futuro). Se crea una tarea de Windows llamada `Nexcell_Backup_Auto` que genera el backup en `C:\backups_nexcell`. Al programar uno nuevo, reemplaza al anterior. |
| **Restaurar backup** | Pide confirmación y una **doble autorización**: usuario y contraseña de un Administrador **y** de un Gerente. Luego elegís el archivo `.sql` a restaurar. Se recomienda reiniciar el sistema después. |

### Consideraciones importantes

- **Ejecutá el IDE (o el programa) como Administrador** para poder programar backups; si no, Windows rechaza la creación de la tarea ("Error de Permisos").
- El equipo debe estar **encendido** (o en suspensión, ya que la tarea puede despertarlo) a la hora programada.
- Los archivos generados se guardan en `C:\backups_nexcell`. Restringí el acceso a esa carpeta, porque los backups contienen los datos del negocio.
- **Restaurar reemplaza los datos actuales** de la base con los del archivo elegido. Hacé un backup manual antes de restaurar.

---

## 10. Solución de problemas

| Problema | Posible causa y solución |
|---|---|
| `Communications link failure` o no conecta a la base | MySQL no está iniciado, o el puerto/usuario/contraseña en `persistence.xml` son incorrectos. |
| `Unknown database 'nexcell_db'` | Falta crear la base de datos (paso 4). |
| `PROCEDURE ... does not exist` | Falta ejecutar el script de procedimientos almacenados (paso 5). |
| Se pierden los datos al reiniciar | `hibernate.hbm2ddl.auto` quedó en `create`; cambialo a `update` (paso 7). |
| Errores de librerías (`ClassNotFoundException`, imports en rojo) | Maven no descargó las dependencias; recargá el proyecto (paso 3). |
| `Stock insuficiente en la base de datos.` | La venta se canceló completa porque algún producto no tenía stock suficiente. Es el comportamiento esperado. |
| Error de versión de Java | Verificá que el IDE use un JDK 17 o superior (*File > Project Structure > SDK*). |
| El backup manual falla o dice "Error crítico de sistema" | La ruta de `mysqldump.exe` en `BackupController` es incorrecta, el puerto no coincide, o falta `NEXCELL_DB_PASS` (sección 9). |
| "Windows rechazó la orden. Ejecute su IDE como Administrador." | Al programar el backup faltan permisos. Abrí el IDE o el programa con *Ejecutar como administrador*. |
| "Autorización denegada" al restaurar | Hay que ingresar credenciales válidas de un Administrador y de un Gerente a la vez. |
