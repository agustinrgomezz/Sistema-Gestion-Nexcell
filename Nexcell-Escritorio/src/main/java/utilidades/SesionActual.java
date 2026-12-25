package utilidades;

/**
 * Usuario que inició sesión en la aplicación. Lo usa el asistente de IA para guardar
 * el historial de conversaciones a nombre de cada usuario.
 */
public final class SesionActual {

    private static volatile Long usuarioId;

    private SesionActual() {
    }

    public static void iniciar(Long id) {
        usuarioId = id;
    }

    public static void cerrar() {
        usuarioId = null;
    }

    /** ID del usuario logueado, o null si no hay sesión. */
    public static Long getUsuarioId() {
        return usuarioId;
    }
}
