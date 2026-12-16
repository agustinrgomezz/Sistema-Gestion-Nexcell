package vista;

import utilidades.AsistenteClient;
import utilidades.AsistenteClient.AsistenteException;
import utilidades.GestorLogs;

import javax.swing.*;
import javax.swing.text.html.HTMLEditorKit;
import javax.swing.text.html.StyleSheet;
import java.awt.*;
import java.util.concurrent.ExecutionException;
import java.util.regex.Pattern;

/**
 * Ventana de chat con el asistente de IA de Nexcell (solo consultas).
 * Cada ventana abierta es una conversación nueva; al cerrarla (o al cerrar sesión) se pierde el contexto.
 */
public class AsistenteUI extends JDialog {

    private static final String SALUDO =
            "Hola, soy el asistente de Nexcell. Puedo consultar stock, precios, categorías, clientes, "
            + "historial de compras y estadísticas de ventas.";

    private final AsistenteClient cliente = new AsistenteClient();
    private final JEditorPane panelChat = new JEditorPane();
    private final JTextField campoEntrada = new JTextField();
    private final JButton btnEnviar = new JButton("Enviar");
    private final JLabel lblEstado = new JLabel(" ");
    private final StringBuilder conversacion = new StringBuilder();

    /** Botón listo para agregar a cualquier pantalla: abre (o trae al frente) el asistente. */
    public static JButton crearBoton(Window padre) {
        JButton boton = new JButton("Asistente");
        boton.setCursor(new Cursor(Cursor.HAND_CURSOR));
        boton.setToolTipText("Consultar stock, precios, clientes y ventas con el asistente de IA");
        final AsistenteUI[] abierto = {null};
        boton.addActionListener(e -> {
            if (abierto[0] != null && abierto[0].isDisplayable()) {
                abierto[0].toFront();
                return;
            }
            abierto[0] = new AsistenteUI(padre);
            abierto[0].setVisible(true);
        });
        return boton;
    }

    public AsistenteUI(Window padre) {
        super(padre, "Asistente Nexcell", ModalityType.MODELESS);
        setDefaultCloseOperation(DISPOSE_ON_CLOSE);
        setSize(580, 660);
        setLocationRelativeTo(padre);
        setLayout(new BorderLayout(8, 8));

        configurarPanelChat();
        JScrollPane scroll = new JScrollPane(panelChat);
        scroll.setBorder(BorderFactory.createEmptyBorder(10, 10, 0, 10));
        add(scroll, BorderLayout.CENTER);

        JPanel inferior = new JPanel(new BorderLayout(8, 6));
        inferior.setBorder(BorderFactory.createEmptyBorder(0, 10, 10, 10));
        lblEstado.setForeground(UIManager.getColor("Label.disabledForeground"));
        inferior.add(lblEstado, BorderLayout.NORTH);
        inferior.add(campoEntrada, BorderLayout.CENTER);
        inferior.add(btnEnviar, BorderLayout.EAST);
        add(inferior, BorderLayout.SOUTH);

        btnEnviar.addActionListener(e -> enviar());
        campoEntrada.addActionListener(e -> enviar());
        getRootPane().setDefaultButton(btnEnviar);

        agregarAsistente(SALUDO);
        if (!cliente.estaConfigurado()) {
            agregarError("El asistente no está configurado: falta la variable de entorno NEXCELL_AI_API_KEY.");
            campoEntrada.setEnabled(false);
            btnEnviar.setEnabled(false);
        } else {
            SwingUtilities.invokeLater(campoEntrada::requestFocusInWindow);
        }
    }

    private void configurarPanelChat() {
        HTMLEditorKit kit = new HTMLEditorKit();
        StyleSheet estilos = kit.getStyleSheet();
        estilos.addRule("body { font-family: 'Segoe UI', sans-serif; font-size: 13pt; color: "
                + hex(color("Label.foreground", Color.WHITE)) + "; }");
        estilos.addRule("p { margin-top: 0; margin-bottom: 10px; }");
        panelChat.setEditorKit(kit);
        panelChat.setEditable(false);
        panelChat.setBackground(color("EditorPane.background", new Color(20, 30, 50)));
    }

    private void enviar() {
        final String texto = campoEntrada.getText().trim();
        if (texto.isEmpty()) {
            return;
        }
        agregarUsuario(texto);
        campoEntrada.setText("");
        setOcupado(true);

        new SwingWorker<String, Void>() {
            @Override
            protected String doInBackground() throws Exception {
                return cliente.enviar(texto); // bloqueante: por eso va en segundo plano
            }

            @Override
            protected void done() {
                try {
                    agregarAsistente(get());
                } catch (ExecutionException e) {
                    Throwable causa = e.getCause();
                    String mensaje = (causa instanceof AsistenteException)
                            ? causa.getMessage() : "Ocurrió un error inesperado.";
                    agregarError(mensaje);
                    GestorLogs.registrar(GestorLogs.Nivel.ALERTA, "ASISTENTE", "Consulta fallida: " + mensaje);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    setOcupado(false);
                    campoEntrada.requestFocusInWindow();
                }
            }
        }.execute();
    }

    private void setOcupado(boolean ocupado) {
        campoEntrada.setEnabled(!ocupado);
        btnEnviar.setEnabled(!ocupado);
        lblEstado.setText(ocupado ? "El asistente está escribiendo..." : " ");
    }

    // ---- Armado del historial ----

    private void agregarUsuario(String texto) {
        agregar("<p><b style=\"color:" + hex(new Color(255, 120, 30)) + "\">Vos</b><br>" + formatear(texto) + "</p>");
    }

    private void agregarAsistente(String texto) {
        agregar("<p><b style=\"color:" + hex(new Color(60, 138, 255)) + "\">Asistente</b><br>" + formatear(texto) + "</p>");
    }

    private void agregarError(String texto) {
        agregar("<p style=\"color:" + hex(new Color(224, 82, 82)) + "\">" + formatear(texto) + "</p>");
    }

    private void agregar(String html) {
        conversacion.append(html);
        panelChat.setText("<html><body>" + conversacion + "</body></html>");
        SwingUtilities.invokeLater(() -> panelChat.setCaretPosition(panelChat.getDocument().getLength()));
    }

    private static Color color(String clave, Color porDefecto) {
        Color c = UIManager.getColor(clave);
        return c != null ? c : porDefecto;
    }

    private static String hex(Color c) {
        return String.format("#%02x%02x%02x", c.getRed(), c.getGreen(), c.getBlue());
    }

    // ---- Texto del modelo -> HTML simple ----

    // Java Swing muestra mal la mayoría de los emojis (cuadraditos): se quitan solo en pantalla.
    private static final Pattern EMOJIS = Pattern.compile(
            "[\\x{1F000}-\\x{1FAFF}\\x{2600}-\\x{27BF}\\x{2B00}-\\x{2BFF}\\x{FE0F}\\x{200D}\\x{20E3}]");
    private static final Pattern LINEA_DE_TABLA = Pattern.compile("(?m)^\\s*\\|?[\\s:|-]*-[\\s:|-]*\\|[\\s:|-]*$\\n?");
    private static final Pattern TITULO = Pattern.compile("(?m)^#{1,6}\\s*");
    private static final Pattern ITEM = Pattern.compile("(?m)^[ \\t]*[-*][ \\t]+");
    private static final Pattern NEGRITA = Pattern.compile("\\*\\*(.+?)\\*\\*");

    /** Escapa el HTML y convierte el Markdown básico (negrita, listas, saltos de línea). */
    public static String formatear(String texto) {
        if (texto == null) {
            return "";
        }
        String t = EMOJIS.matcher(texto).replaceAll("");
        t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
        t = LINEA_DE_TABLA.matcher(t).replaceAll("");
        t = TITULO.matcher(t).replaceAll("");
        t = ITEM.matcher(t).replaceAll("&bull; ");
        t = NEGRITA.matcher(t).replaceAll("<b>$1</b>");
        t = t.trim().replace("\r\n", "\n").replace("\n", "<br>");
        return t.replaceAll("(<br>){3,}", "<br><br>");
    }
}
