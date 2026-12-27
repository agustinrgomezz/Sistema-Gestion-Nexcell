package vista;

import utilidades.AsistenteClient;
import utilidades.AsistenteClient.AsistenteException;
import utilidades.AsistenteClient.Conversacion;
import utilidades.AsistenteClient.Mensaje;
import utilidades.GestorLogs;
import utilidades.SesionActual;

import javax.swing.*;
import javax.swing.text.html.HTMLEditorKit;
import javax.swing.text.html.StyleSheet;
import java.awt.*;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.regex.Pattern;

/**
 * Ventana de chat con el asistente de IA de Nexcell (solo consultas).
 * Las conversaciones se guardan a nombre del usuario que inició sesión. Al abrir la ventana se
 * retoma la última conversación (como en un chat de mensajería); con "Nueva" se empieza otra y la
 * anterior queda en el selector "Historial", desde donde se puede retomar o eliminar.
 */
public class AsistenteUI extends JDialog {

    private static final String SALUDO =
            "Hola, soy el asistente de Nexcell. Puedo consultar stock, precios, categorías, clientes, "
            + "historial de compras y estadísticas de ventas.";

    private final AsistenteClient cliente = new AsistenteClient(SesionActual.getUsuarioId());
    private final JEditorPane panelChat = new JEditorPane();
    private final JTextField campoEntrada = new JTextField();
    private final JButton btnEnviar = new JButton("Enviar");
    private final JLabel lblEstado = new JLabel(" ");
    private final StringBuilder conversacion = new StringBuilder();

    // Historial (solo si hay un usuario identificado)
    private final JComboBox<String> comboHistorial = new JComboBox<>();
    private final JButton btnNueva = new JButton("Nueva");
    private final JButton btnEliminar = new JButton("Eliminar");
    private List<Conversacion> guardadas = new ArrayList<>();
    private boolean actualizandoCombo = false;
    private boolean primeraCarga = true;      // la retoma automática ocurre solo al abrir la ventana
    private boolean huboInteraccion = false;  // si el usuario ya escribió o eligió algo, no se pisa su pantalla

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
        setSize(620, 680);
        setLocationRelativeTo(padre);
        setLayout(new BorderLayout(8, 8));

        if (cliente.guardaHistorial()) {
            JPanel arriba = new JPanel(new BorderLayout(8, 0));
            arriba.setBorder(BorderFactory.createEmptyBorder(10, 10, 0, 10));
            comboHistorial.setToolTipText("Conversaciones anteriores");
            arriba.add(comboHistorial, BorderLayout.CENTER);
            JPanel botones = new JPanel(new FlowLayout(FlowLayout.RIGHT, 6, 0));
            botones.add(btnNueva);
            botones.add(btnEliminar);
            arriba.add(botones, BorderLayout.EAST);
            add(arriba, BorderLayout.NORTH);

            btnNueva.setToolTipText("Empezar una conversación nueva");
            btnEliminar.setToolTipText("Eliminar del historial la conversación abierta");
            btnNueva.addActionListener(e -> nuevaConversacion());
            btnEliminar.addActionListener(e -> eliminarConversacion());
            comboHistorial.addActionListener(e -> alElegirConversacion());
            refrescarCombo();
        }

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
            comboHistorial.setEnabled(false);
            btnNueva.setEnabled(false);
            btnEliminar.setEnabled(false);
        } else {
            SwingUtilities.invokeLater(campoEntrada::requestFocusInWindow);
            cargarLista();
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

    // ---- Enviar ----

    private void enviar() {
        final String texto = campoEntrada.getText().trim();
        if (texto.isEmpty()) {
            return;
        }
        huboInteraccion = true;
        agregarUsuario(texto);
        campoEntrada.setText("");
        setOcupado(true, "El asistente está escribiendo...");

        new SwingWorker<String, Void>() {
            @Override
            protected String doInBackground() throws Exception {
                return cliente.enviar(texto); // bloqueante: por eso va en segundo plano
            }

            @Override
            protected void done() {
                try {
                    agregarAsistente(get());
                    cargarLista(); // la conversación nueva (o su fecha) aparece en el historial
                } catch (ExecutionException e) {
                    String mensaje = mensajeDe(e);
                    agregarError(mensaje);
                    GestorLogs.registrar(GestorLogs.Nivel.ALERTA, "ASISTENTE", "Consulta fallida: " + mensaje);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    setOcupado(false, " ");
                    campoEntrada.requestFocusInWindow();
                }
            }
        }.execute();
    }

    // ---- Historial ----

    /** Pide a la API la lista de conversaciones del usuario y actualiza el selector. */
    private void cargarLista() {
        if (!cliente.guardaHistorial() || !cliente.estaConfigurado()) {
            return;
        }
        new SwingWorker<List<Conversacion>, Void>() {
            @Override
            protected List<Conversacion> doInBackground() throws Exception {
                return cliente.listarConversaciones();
            }

            @Override
            protected void done() {
                try {
                    guardadas = get();
                } catch (ExecutionException e) {
                    guardadas = new ArrayList<>();
                    GestorLogs.registrar(GestorLogs.Nivel.ALERTA, "ASISTENTE",
                            "No se pudo cargar el historial: " + mensajeDe(e));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
                refrescarCombo();
                if (primeraCarga) {
                    primeraCarga = false;
                    if (!huboInteraccion && !guardadas.isEmpty()) {
                        abrirConversacion(guardadas.get(0)); // la más reciente
                    }
                }
            }
        }.execute();
    }

    /** Vuelve a llenar el selector y deja marcada la conversación abierta (si está guardada). */
    private void refrescarCombo() {
        actualizandoCombo = true;
        comboHistorial.removeAllItems();
        comboHistorial.addItem("Historial de conversaciones (" + guardadas.size() + ")");
        int seleccion = 0;
        for (int i = 0; i < guardadas.size(); i++) {
            comboHistorial.addItem(guardadas.get(i).toString());
            if (guardadas.get(i).id.equals(cliente.getConversationId())) {
                seleccion = i + 1;
            }
        }
        comboHistorial.setSelectedIndex(seleccion);
        actualizandoCombo = false;
    }

    private void alElegirConversacion() {
        int i = comboHistorial.getSelectedIndex();
        if (actualizandoCombo || i <= 0 || i > guardadas.size()) {
            return;
        }
        Conversacion elegida = guardadas.get(i - 1);
        if (elegida.id.equals(cliente.getConversationId())) {
            return;
        }
        huboInteraccion = true;
        abrirConversacion(elegida);
    }

    /** Trae una conversación guardada, la muestra y deja el chat listo para seguirla. */
    private void abrirConversacion(Conversacion elegida) {
        setOcupado(true, "Cargando conversación...");
        new SwingWorker<List<Mensaje>, Void>() {
            @Override
            protected List<Mensaje> doInBackground() throws Exception {
                return cliente.cargarConversacion(elegida.id);
            }

            @Override
            protected void done() {
                try {
                    mostrar(get());
                    refrescarCombo(); // deja marcada la conversación abierta
                } catch (ExecutionException e) {
                    agregarError(mensajeDe(e));
                    cargarLista();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    setOcupado(false, " ");
                    campoEntrada.requestFocusInWindow();
                }
            }
        }.execute();
    }

    private void nuevaConversacion() {
        huboInteraccion = true;
        cliente.nuevaConversacion();
        conversacion.setLength(0);
        agregarAsistente(SALUDO);
        refrescarCombo();
        campoEntrada.requestFocusInWindow();
    }

    private void eliminarConversacion() {
        final String id = cliente.getConversationId();
        if (id == null) {
            JOptionPane.showMessageDialog(this, "Todavía no hay una conversación guardada para eliminar.",
                    "Eliminar conversación", JOptionPane.INFORMATION_MESSAGE);
            return;
        }
        int r = JOptionPane.showConfirmDialog(this,
                "¿Eliminar esta conversación del historial?\nNo se puede deshacer.",
                "Eliminar conversación", JOptionPane.YES_NO_OPTION, JOptionPane.WARNING_MESSAGE);
        if (r != JOptionPane.YES_OPTION) {
            return;
        }
        setOcupado(true, "Eliminando...");
        new SwingWorker<Void, Void>() {
            @Override
            protected Void doInBackground() throws Exception {
                cliente.eliminarConversacion(id);
                return null;
            }

            @Override
            protected void done() {
                try {
                    get();
                    nuevaConversacion();
                } catch (ExecutionException e) {
                    agregarError(mensajeDe(e));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    setOcupado(false, " ");
                    cargarLista();
                }
            }
        }.execute();
    }

    /** Reemplaza lo que se ve por los mensajes de una conversación guardada. */
    private void mostrar(List<Mensaje> mensajes) {
        conversacion.setLength(0);
        for (Mensaje m : mensajes) {
            conversacion.append("user".equals(m.rol) ? htmlUsuario(m.contenido) : htmlAsistente(m.contenido));
        }
        renderizar();
    }

    private static String mensajeDe(ExecutionException e) {
        Throwable causa = e.getCause();
        return (causa instanceof AsistenteException) ? causa.getMessage() : "Ocurrió un error inesperado.";
    }

    private void setOcupado(boolean ocupado, String estado) {
        campoEntrada.setEnabled(!ocupado);
        btnEnviar.setEnabled(!ocupado);
        comboHistorial.setEnabled(!ocupado);
        btnNueva.setEnabled(!ocupado);
        btnEliminar.setEnabled(!ocupado);
        lblEstado.setText(estado);
    }

    // ---- Armado del historial en pantalla ----

    private static String htmlUsuario(String texto) {
        return "<p><b style=\"color:" + hex(new Color(255, 120, 30)) + "\">Vos</b><br>" + formatear(texto) + "</p>";
    }

    private static String htmlAsistente(String texto) {
        return "<p><b style=\"color:" + hex(new Color(60, 138, 255)) + "\">Asistente</b><br>" + formatear(texto) + "</p>";
    }

    private void agregarUsuario(String texto) {
        agregar(htmlUsuario(texto));
    }

    private void agregarAsistente(String texto) {
        agregar(htmlAsistente(texto));
    }

    private void agregarError(String texto) {
        agregar("<p style=\"color:" + hex(new Color(224, 82, 82)) + "\">" + formatear(texto) + "</p>");
    }

    private void agregar(String html) {
        conversacion.append(html);
        renderizar();
    }

    private void renderizar() {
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
