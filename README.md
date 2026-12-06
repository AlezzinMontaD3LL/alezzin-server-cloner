<div align="center">
  <img src="docs/banner-alezzin.svg" alt="Alezzin Server Cloner" width="100%">
</div>

# Alezzin Server Cloner

**Clona la estructura de un servidor de Discord en otro servidor que tÃº administres.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D6?logo=windows&logoColor=white)](#)
[![Licencia](https://img.shields.io/badge/Licencia-MIT-22C55E)](LICENSE)
[![Estado](https://img.shields.io/badge/Estado-estable-22C55E)](#)

> [!WARNING]
> **Los selfbots violan los TÃ©rminos de Servicio de Discord.** Este proyecto se publica Ãºnicamente con fines educativos y de investigaciÃ³n. Ãšsalo solo con tu propia cuenta y bajo tu responsabilidad. No estÃ¡ afiliado ni respaldado por Discord.

---

## Vista rÃ¡pida

![Interfaz de terminal](docs/terminal.png)

---

## QuÃ© hace

| FunciÃ³n | Soporte |
|---|---|
| Nombre, icono, banner y splash del servidor | SÃ­ |
| Roles: color, permisos, hoist y posiciÃ³n | SÃ­ |
| CategorÃ­as y orden | SÃ­ |
| Canales de texto: tema, slowmode y NSFW | SÃ­ |
| Canales de voz: bitrate y lÃ­mite de usuarios | SÃ­ |
| Permisos por canal (overwrites) | SÃ­ |
| Emojis estÃ¡ticos y animados | SÃ­ |
| Stickers | SÃ­ |
| Mensajes por webhook | Opcional |
| Limpiar el servidor destino antes de clonar | Opcional |

El clonado se ejecuta en paralelo y respeta los lÃ­mites de la API de Discord leyendo las cabeceras `X-RateLimit-*` y gestionando los `429` con `retry_after`.

---

## Requisitos

- **Python 3.11 o superior**.
- Una cuenta de Discord con acceso al servidor de origen.
- Permisos de **Administrador** (o `Gestionar canales` + `Gestionar roles`) en el servidor de destino.
- Un token de **usuario**, no de bot.

En el servidor de origen basta con poder **ver los canales**: se copia todo lo que tu cuenta puede ver.

---

## InstalaciÃ³n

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
2. Pega tu token de usuario. Se guarda en `config.json` para la prÃ³xima vez.
3. Elige el **servidor de origen** y el **servidor de destino** desde la lista.
4. Selecciona un modo:

| Modo | QuÃ© copia |
|---|---|
| **1 Â· RÃ¡pido** | CategorÃ­as, canales y permisos. |
| **2 Â· Personalizado** | TÃº eliges quÃ© bloques copiar. |
| **3 Â· Todo sin mensajes** | Ajustes, roles, canales, permisos, emojis y stickers. |
| **4 Â· Todo + mensajes** | Igual que el 3 y ademÃ¡s mensajes recientes por webhook. |

5. Confirma. Al terminar, los roles y el orden de los canales se restauran en una sola peticiÃ³n masiva.

> En los modos 3 y 4 puedes vaciar el servidor destino antes de empezar. Esa acciÃ³n borra canales, roles, emojis y stickers: Ãºsala solo si estÃ¡s seguro.

### Si aparece `403 Missing Permissions`

Discord estÃ¡ rechazando la acciÃ³n porque la cuenta del token no es propietaria del servidor destino y no tiene un rol con **Administrador**. La herramienta comprueba esto antes de empezar y se detiene con un mensaje claro. No hay cÃ³digo que pueda saltarse ese lÃ­mite.

### Problemas al pegar

Usa `Ctrl+V`, clic derecho o `Shift+Insert`. Si tu terminal no pega, copia el valor y pulsa **Enter** en un campo vacÃ­o: la herramienta lo lee del portapapeles.

---

## ConfiguraciÃ³n

El archivo `config.json` se crea solo en el primer uso y **no se sube al repositorio** (estÃ¡ en `.gitignore`). Puedes usar `config.example.json` como plantilla:

```json
{
  "token": "",
  "last_source": "",
  "last_target": ""
}
```

| Campo | DescripciÃ³n |
|---|---|
| `token` | Token de usuario. Nunca lo compartas. |
| `last_source` | Ãšltimo servidor de origen. |
| `last_target` | Ãšltimo servidor de destino. |

---

## Estructura

```text
alezzin-server-cloner/
â”œâ”€ main.py            # Interfaz de terminal y flujo principal
â”œâ”€ cloner.py          # LÃ³gica de clonado
â”œâ”€ api.py             # Cliente REST de Discord con control de rate limits
â”œâ”€ iniciar.bat        # InstalaciÃ³n y arranque en Windows
â”œâ”€ requirements.txt
â”œâ”€ config.example.json
â””â”€ docs/
   â”œâ”€ banner.svg
   â””â”€ terminal.png
```

---

## Seguridad

- El token da acceso completo a tu cuenta. **No lo publiques, no lo compartas y no lo subas a Git.**
- Si crees que se ha filtrado, cierra la sesiÃ³n de esa cuenta en Discord y cambia la contraseÃ±a; el token dejarÃ¡ de ser vÃ¡lido.
- Revisa siempre el servidor de destino antes de activar el borrado.
- Este repositorio no incluye tokens, IDs ni datos de servidores reales.

---

## Licencia

Distribuido bajo licencia **MIT**. Consulta [LICENSE](LICENSE).

<div align="center">

**Â© 2026 AlezzinMontana.DLL**

Hecho por [AlezzinMontana.DLL](https://github.com/DevAlezzinMontana)

</div>
