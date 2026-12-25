package utilidades;

import java.io.IOException;
import java.net.ConnectException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpConnectTimeoutException;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

/**
 * Cliente HTTP del asistente de IA de Nexcell (la API de Python).
 *
 * Configuración por variables de entorno (nunca en el código):
 *   NEXCELL_AI_API_KEY  -> API key del asistente (obligatoria; la key original "nxc_...", NO el hash)
 *   NEXCELL_AI_API_URL  -> dirección de la API (opcional, por defecto http://localhost:8000)
 *
 * Si se crea con el ID de un usuario, la API guarda sus conversaciones en la base de datos
 * y este cliente puede listarlas, retomarlas y eliminarlas.
 *
 * Todos los métodos de red son BLOQUEANTES: llamarlos siempre desde un SwingWorker.
 */
public class AsistenteClient {

    public static final int MAX_MENSAJE = 2000;

    /** Error con un mensaje listo para mostrarle al usuario. */
    public static class AsistenteException extends Exception {
        public AsistenteException(String mensaje) {
            super(mensaje);
        }
    }

    /** Resumen de una conversación guardada. */
    public static class Conversacion {
        public final String id;
        public final String titulo;
        public final String actualizada;

        public Conversacion(String id, String titulo, String actualizada) {
            this.id = id;
            this.titulo = titulo;
            this.actualizada = actualizada;
        }

        @Override
        public String toString() {
            String fecha = actualizada.length() >= 16 ? actualizada.substring(0, 16) : actualizada;
            return fecha + "  -  " + (titulo.isBlank() ? "Conversación" : titulo);
        }
    }

    /** Un mensaje del historial: rol "user" o "assistant". */
    public static class Mensaje {
        public final String rol;
        public final String contenido;

        public Mensaje(String rol, String contenido) {
            this.rol = rol;
            this.contenido = contenido;
        }
    }

    private final HttpClient http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1) // uvicorn no habla HTTP/2: evita fallos en los POST
            .connectTimeout(Duration.ofSeconds(5))
            .build();
    private final String baseUrl;
    private final String apiKey;
    private final Long usuarioId;
    private String conversationId;

    public AsistenteClient() {
        this(null);
    }

    /** Con usuarioId, las conversaciones se guardan a su nombre en la base de datos. */
    public AsistenteClient(Long usuarioId) {
        this(System.getenv("NEXCELL_AI_API_URL"), System.getenv("NEXCELL_AI_API_KEY"), usuarioId);
    }

    public AsistenteClient(String baseUrl, String apiKey) {
        this(baseUrl, apiKey, null);
    }

    public AsistenteClient(String baseUrl, String apiKey, Long usuarioId) {
        String url = (baseUrl == null || baseUrl.isBlank()) ? "http://localhost:8000" : baseUrl.trim();
        while (url.endsWith("/")) {
            url = url.substring(0, url.length() - 1);
        }
        this.baseUrl = url;
        this.apiKey = apiKey == null ? "" : apiKey.trim();
        this.usuarioId = usuarioId;
    }

    public boolean estaConfigurado() {
        return !apiKey.isEmpty();
    }

    public String getBaseUrl() {
        return baseUrl;
    }

    /** true si las conversaciones de este cliente se guardan (hay un usuario identificado). */
    public boolean guardaHistorial() {
        return usuarioId != null;
    }

    public String getConversationId() {
        return conversationId;
    }

    /** Descarta el contexto: la próxima consulta empieza una conversación nueva. */
    public void nuevaConversacion() {
        conversationId = null;
    }

    // ---- Chat ----

    public String enviar(String mensaje) throws AsistenteException {
        exigirConfigurado();
        String texto = mensaje == null ? "" : mensaje.trim();
        if (texto.isEmpty()) {
            throw new AsistenteException("Escribí una consulta.");
        }
        if (texto.length() > MAX_MENSAJE) {
            throw new AsistenteException("La consulta es demasiado larga (máximo " + MAX_MENSAJE + " caracteres).");
        }

        HttpRequest.Builder pedido = base("/api/v1/chat")
                .timeout(Duration.ofSeconds(60))
                .header("Content-Type", "application/json; charset=utf-8");
        if (conversationId != null) {
            pedido.header("X-Conversation-ID", conversationId);
        }
        pedido.POST(HttpRequest.BodyPublishers.ofString("{\"mensaje\":" + comillas(texto) + "}", StandardCharsets.UTF_8));

        HttpResponse<String> respuesta = ejecutar(pedido);
        if (respuesta.statusCode() == 200) {
            String texto200 = leerCampoTexto(respuesta.body(), "respuesta");
            if (texto200 == null) {
                System.err.println("[Asistente] Respuesta ilegible: " + recortar(respuesta.body()));
                throw new AsistenteException("El asistente devolvió una respuesta ilegible.");
            }
            String cid = leerCampoTexto(respuesta.body(), "conversation_id");
            if (cid != null && !cid.isBlank()) {
                conversationId = cid;
            }
            return texto200;
        }
        throw errorDeEstado(respuesta);
    }

    // ---- Historial (requiere usuario identificado) ----

    /** Conversaciones guardadas del usuario, las más recientes primero. */
    public List<Conversacion> listarConversaciones() throws AsistenteException {
        exigirHistorial();
        HttpResponse<String> r = ejecutar(base("/api/v1/conversations").timeout(Duration.ofSeconds(15)).GET());
        if (r.statusCode() != 200) {
            throw errorDeEstado(r);
        }
        List<Conversacion> lista = new ArrayList<>();
        for (String obj : leerArray(r.body(), "conversations")) {
            String id = leerCampoTexto(obj, "conversation_id");
            if (id != null) {
                lista.add(new Conversacion(id, nz(leerCampoTexto(obj, "titulo")), nz(leerCampoTexto(obj, "actualizada"))));
            }
        }
        return lista;
    }

    /** Trae los mensajes de una conversación guardada y la deja como la conversación actual. */
    public List<Mensaje> cargarConversacion(String id) throws AsistenteException {
        exigirHistorial();
        HttpResponse<String> r = ejecutar(base("/api/v1/conversations/" + id).timeout(Duration.ofSeconds(15)).GET());
        if (r.statusCode() != 200) {
            throw errorDeEstado(r);
        }
        List<Mensaje> mensajes = new ArrayList<>();
        for (String obj : leerArray(r.body(), "messages")) {
            String rol = leerCampoTexto(obj, "role");
            String contenido = leerCampoTexto(obj, "content");
            if (rol != null && contenido != null) {
                mensajes.add(new Mensaje(rol, contenido));
            }
        }
        conversationId = id;
        return mensajes;
    }

    public void eliminarConversacion(String id) throws AsistenteException {
        exigirHistorial();
        HttpResponse<String> r = ejecutar(base("/api/v1/conversations/" + id).timeout(Duration.ofSeconds(15)).DELETE());
        if (r.statusCode() != 200) {
            throw errorDeEstado(r);
        }
        if (id.equals(conversationId)) {
            conversationId = null;
        }
    }

    // ---- Comunicación ----

    private HttpRequest.Builder base(String ruta) {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create(baseUrl + ruta)).header("X-API-Key", apiKey);
        if (usuarioId != null) {
            b.header("X-Usuario-ID", usuarioId.toString());
        }
        return b;
    }

    private HttpResponse<String> ejecutar(HttpRequest.Builder pedido) throws AsistenteException {
        try {
            return http.send(pedido.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        } catch (ConnectException | HttpConnectTimeoutException e) {
            throw new AsistenteException("No se pudo conectar con el asistente en " + baseUrl + ". ¿Está encendida la API?");
        } catch (HttpTimeoutException e) {
            throw new AsistenteException("El asistente tardó demasiado en responder. Probá de nuevo.");
        } catch (IOException e) {
            System.err.println("[Asistente] Falló la comunicación: " + e);
            throw new AsistenteException("Falló la comunicación con el asistente.");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AsistenteException("La consulta fue cancelada.");
        }
    }

    private AsistenteException errorDeEstado(HttpResponse<String> respuesta) {
        int estado = respuesta.statusCode();
        // Detalle técnico para la consola (el usuario ve solo el mensaje amigable)
        System.err.println("[Asistente] HTTP " + estado + " -> " + recortar(respuesta.body()));
        String detalle = nz(leerCampoTexto(respuesta.body(), "detail"));

        if (estado == 401) {
            return new AsistenteException("La API key del asistente no es válida. Revisá la variable NEXCELL_AI_API_KEY.");
        }
        if (estado == 404) {
            return new AsistenteException("Esa conversación ya no existe. Empezá una nueva.");
        }
        if (estado == 429) {
            return new AsistenteException("Hay demasiadas consultas seguidas. Esperá unos segundos e intentá de nuevo.");
        }
        if (estado == 400 && detalle.contains("X-Usuario-ID")) {
            return new AsistenteException("Tu usuario no está habilitado para usar el asistente.");
        }
        if (estado == 400 || estado == 422) {
            return new AsistenteException("El asistente no pudo entender la consulta. Probá con otras palabras.");
        }
        return new AsistenteException("El asistente tuvo un problema (código " + estado + "). Intentá de nuevo en un momento.");
    }

    private void exigirConfigurado() throws AsistenteException {
        if (!estaConfigurado()) {
            throw new AsistenteException("El asistente no está configurado: falta la variable de entorno NEXCELL_AI_API_KEY.");
        }
    }

    private void exigirHistorial() throws AsistenteException {
        exigirConfigurado();
        if (usuarioId == null) {
            throw new AsistenteException("El historial requiere haber iniciado sesión.");
        }
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }

    private static String recortar(String s) {
        if (s == null) {
            return "(vacío)";
        }
        return s.length() > 500 ? s.substring(0, 500) + "..." : s;
    }

    // ---- JSON mínimo (sin librerías externas) ----

    /** Convierte un texto en un string JSON válido, con sus comillas. */
    static String comillas(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        return sb.append('"').toString();
    }

    /** Lee el valor de texto de un campo del objeto JSON de primer nivel; null si no existe o no es texto. */
    static String leerCampoTexto(String json, String campo) {
        if (json == null) {
            return null;
        }
        int[] pos = {0};
        saltarEspacios(json, pos);
        if (pos[0] >= json.length() || json.charAt(pos[0]) != '{') {
            return null;
        }
        pos[0]++;
        while (true) {
            saltarEspacios(json, pos);
            if (pos[0] >= json.length() || json.charAt(pos[0]) == '}') {
                return null;
            }
            String clave = leerString(json, pos);
            if (clave == null) {
                return null;
            }
            saltarEspacios(json, pos);
            if (pos[0] >= json.length() || json.charAt(pos[0]) != ':') {
                return null;
            }
            pos[0]++;
            saltarEspacios(json, pos);
            if (pos[0] >= json.length()) {
                return null;
            }
            if (json.charAt(pos[0]) == '"') {
                String valor = leerString(json, pos);
                if (valor == null) {
                    return null;
                }
                if (clave.equals(campo)) {
                    return valor;
                }
            } else {
                saltarValor(json, pos);
            }
            saltarEspacios(json, pos);
            if (pos[0] < json.length() && json.charAt(pos[0]) == ',') {
                pos[0]++;
            }
        }
    }

    /**
     * Devuelve los elementos de una lista JSON de primer nivel (cada uno como texto JSON, listo para
     * pasarlo a leerCampoTexto). Lista vacía si el campo no existe o no es una lista.
     */
    static List<String> leerArray(String json, String campo) {
        List<String> elementos = new ArrayList<>();
        if (json == null) {
            return elementos;
        }
        int[] pos = {0};
        saltarEspacios(json, pos);
        if (pos[0] >= json.length() || json.charAt(pos[0]) != '{') {
            return elementos;
        }
        pos[0]++;
        while (true) {
            saltarEspacios(json, pos);
            if (pos[0] >= json.length() || json.charAt(pos[0]) == '}') {
                return elementos;
            }
            String clave = leerString(json, pos);
            if (clave == null) {
                return elementos;
            }
            saltarEspacios(json, pos);
            if (pos[0] >= json.length() || json.charAt(pos[0]) != ':') {
                return elementos;
            }
            pos[0]++;
            saltarEspacios(json, pos);
            if (pos[0] >= json.length()) {
                return elementos;
            }
            if (clave.equals(campo) && json.charAt(pos[0]) == '[') {
                pos[0]++;
                while (true) {
                    saltarEspacios(json, pos);
                    if (pos[0] >= json.length() || json.charAt(pos[0]) == ']') {
                        return elementos;
                    }
                    if (json.charAt(pos[0]) == ',') {
                        pos[0]++;
                        continue;
                    }
                    int inicio = pos[0];
                    saltarValor(json, pos);
                    if (pos[0] == inicio) {
                        return elementos; // JSON mal formado: evita un bucle infinito
                    }
                    elementos.add(json.substring(inicio, pos[0]).trim());
                }
            }
            if (json.charAt(pos[0]) == '"') {
                if (leerString(json, pos) == null) {
                    return elementos;
                }
            } else {
                saltarValor(json, pos);
            }
            saltarEspacios(json, pos);
            if (pos[0] < json.length() && json.charAt(pos[0]) == ',') {
                pos[0]++;
            }
        }
    }

    private static void saltarEspacios(String s, int[] pos) {
        while (pos[0] < s.length() && Character.isWhitespace(s.charAt(pos[0]))) {
            pos[0]++;
        }
    }

    /** Lee un string JSON (con comillas) interpretando los escapes; deja pos después de la comilla final. */
    private static String leerString(String s, int[] pos) {
        if (pos[0] >= s.length() || s.charAt(pos[0]) != '"') {
            return null;
        }
        pos[0]++;
        StringBuilder sb = new StringBuilder();
        while (pos[0] < s.length()) {
            char c = s.charAt(pos[0]++);
            if (c == '"') {
                return sb.toString();
            }
            if (c != '\\') {
                sb.append(c);
                continue;
            }
            if (pos[0] >= s.length()) {
                return null;
            }
            char e = s.charAt(pos[0]++);
            switch (e) {
                case 'n': sb.append('\n'); break;
                case 'r': sb.append('\r'); break;
                case 't': sb.append('\t'); break;
                case 'b': sb.append('\b'); break;
                case 'f': sb.append('\f'); break;
                case 'u':
                    if (pos[0] + 4 > s.length()) {
                        return null;
                    }
                    try {
                        sb.append((char) Integer.parseInt(s.substring(pos[0], pos[0] + 4), 16));
                    } catch (NumberFormatException ex) {
                        return null;
                    }
                    pos[0] += 4;
                    break;
                default: sb.append(e); // \" \\ \/
            }
        }
        return null;
    }

    /** Salta un valor que no es texto (número, booleano, null, lista u objeto). */
    private static void saltarValor(String s, int[] pos) {
        int profundidad = 0;
        while (pos[0] < s.length()) {
            char c = s.charAt(pos[0]);
            if (c == '"') {
                if (leerString(s, pos) == null) {
                    return;
                }
                continue;
            }
            if (c == '{' || c == '[') {
                profundidad++;
            } else if (c == '}' || c == ']') {
                if (profundidad == 0) {
                    return;
                }
                profundidad--;
            } else if (c == ',' && profundidad == 0) {
                return;
            }
            pos[0]++;
        }
    }
}
