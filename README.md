<div align="center">
  <img src="docs/banner-alezzin.svg" alt="Alezzin Server Cloner" width="100%">
</div>

# Alezzin Server Cloner

**Clona la estructura de un servidor de Discord en otro servidor que tú administres.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D6?logo=windows&logoColor=white)](#)
[![Licencia](https://img.shields.io/badge/Licencia-MIT-22C55E)](LICENSE)
[![Estado](https://img.shields.io/badge/Estado-estable-22C55E)](#)

> [!WARNING]
> **Los selfbots violan los Términos de Servicio de Discord.** Este proyecto se publica únicamente con fines educativos y de investigación. Úsalo solo con tu propia cuenta y bajo tu responsabilidad. No está afiliado ni respaldado por Discord.

---

## Vista rápida

![Interfaz de terminal](docs/terminal.png)

---

## Qué hace

| Función | Soporte |
|---|---|
| Nombre, icono, banner y splash del servidor | Sí |
| Roles: color, permisos, hoist y posición | Sí |
| Categorías y orden | Sí |
| Canales de texto: tema, slowmode y NSFW | Sí |
| Canales de voz: bitrate y límite de usuarios | Sí |
| Permisos por canal (overwrites) | Sí |
| Emojis estáticos y animados | Sí |
| Stickers | Sí |
| Mensajes por webhook | Opcional |
| Limpiar el servidor destino antes de clonar | Opcional |

El clonado se ejecuta en paralelo y respeta los límites de la API de Discord leyendo las cabeceras `X-RateLimit-*` y gestionando los `429` con `retry_after`.

---

## Requisitos

- **Python 3.11 o superior**.
- Una cuenta de Discord con acceso al servidor de origen.
- Permisos de **Administrador** (o `Gestionar canales` + `Gestionar roles`) en el servidor de destino.
- Un token de **usuario**, no de bot.

En el servidor de origen basta con poder **ver los canales**: se copia todo lo que tu cuenta puede ver.

---

## Instalación

### Windows (recomendado)

1. Descarga o clona el repositorio.
2. Haz doble clic en **`iniciar.bat`**.
3. La primera vez crea `.venv`, instala las dependencias y abre la herramienta.

### Manual

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
python main.py
```

Dependencias: `httpx`, `rich` y `aiofiles`.

---

## Uso

1. Abre la herramienta.
2. Pega tu token de usuario. Se guarda en `config.json` para la próxima vez.
3. Elige el **servidor de origen** y el **servidor de destino** desde la lista.
4. Selecciona un modo:

| Modo | Qué copia |
|---|---|
| **1 · Rápido** | Categorías, canales y permisos. |
| **2 · Personalizado** | Tú eliges qué bloques copiar. |
| **3 · Todo sin mensajes** | Ajustes, roles, canales, permisos, emojis y stickers. |
| **4 · Todo + mensajes** | Igual que el 3 y además mensajes recientes por webhook. |

5. Confirma. Al terminar, los roles y el orden de los canales se restauran en una sola petición masiva.

> En los modos 3 y 4 puedes vaciar el servidor destino antes de empezar. Esa acción borra canales, roles, emojis y stickers: úsala solo si estás seguro.

### Si aparece `403 Missing Permissions`

Discord está rechazando la acción porque la cuenta del token no es propietaria del servidor destino y no tiene un rol con **Administrador**. La herramienta comprueba esto antes de empezar y se detiene con un mensaje claro. No hay código que pueda saltarse ese límite.

### Problemas al pegar

Usa `Ctrl+V`, clic derecho o `Shift+Insert`. Si tu terminal no pega, copia el valor y pulsa **Enter** en un campo vacío: la herramienta lo lee del portapapeles.

---

## Configuración

El archivo `config.json` se crea solo en el primer uso y **no se sube al repositorio** (está en `.gitignore`). Puedes usar `config.example.json` como plantilla:

```json
{
  "token": "",
  "last_source": "",
  "last_target": ""
}
```

| Campo | Descripción |
|---|---|
| `token` | Token de usuario. Nunca lo compartas. |
| `last_source` | Último servidor de origen. |
| `last_target` | Último servidor de destino. |

---

## Estructura

```text
alezzin-server-cloner/
├─ main.py            # Interfaz de terminal y flujo principal
├─ cloner.py          # Lógica de clonado
├─ api.py             # Cliente REST de Discord con control de rate limits
├─ iniciar.bat        # Instalación y arranque en Windows
├─ requirements.txt
├─ config.example.json
└─ docs/
   ├─ banner-alezzin.svg
   └─ terminal.png
```

---

## Seguridad

- El token da acceso completo a tu cuenta. **No lo publiques, no lo compartas y no lo subas a Git.**
- Si crees que se ha filtrado, cierra la sesión de esa cuenta en Discord y cambia la contraseña; el token dejará de ser válido.
- Revisa siempre el servidor de destino antes de activar el borrado.
- Este repositorio no incluye tokens, IDs ni datos de servidores reales.

---

## Licencia

Distribuido bajo licencia **MIT**. Consulta [LICENSE](LICENSE).

<div align="center">

**© 2026 AlezzinMontana.DLL**

Hecho por [AlezzinMontana.DLL](https://github.com/DevAlezzinMontana)

</div>
