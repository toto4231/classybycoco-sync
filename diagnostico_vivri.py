"""
Diagnóstico de acceso a vivri.center
------------------------------------
Corre la misma prueba desde GitHub Actions y desde tu computadora y compara.

- Si en tu compu responde 200 y en GitHub 405/403 -> bloqueo por dirección/IP (firewall).
- Si en los dos lados falla igual -> el problema está en cómo pedimos la página (método, encabezados).

No necesita instalar nada: solo Python 3.
Uso:  python diagnostico_vivri.py
"""

import json
import urllib.request
import urllib.error

# Páginas a probar. Cambia o agrega las que usen tus scripts.
URLS = [
    "https://www.vivri.center/",
    "https://www.vivri.center/huggie-hexagono-de-oro",
    "https://www.vivri.center/images/thumbs/0054879_huggie-hexagono-de-oro_550.jpeg",
]

NAVEGADOR = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
}

# Variantes: método + encabezados
VARIANTES = [
    ("GET sin encabezados (como un bot)", "GET", {"User-Agent": "Python-urllib/3"}),
    ("GET como navegador", "GET", NAVEGADOR),
    ("HEAD como navegador", "HEAD", NAVEGADOR),
]

# Encabezados que delatan el firewall o servidor
PISTAS = [
    "server", "cf-ray", "cf-cache-status", "x-sucuri-id", "x-sucuri-block",
    "x-akamai", "akamai-grn", "x-amz-cf-id", "x-iinfo", "x-cdn", "via",
    "x-powered-by", "x-aspnet-version", "allow", "set-cookie", "content-type",
]


def ip_publica():
    try:
        with urllib.request.urlopen("https://api.ipify.org?format=json", timeout=10) as r:
            return json.loads(r.read().decode())["ip"]
    except Exception as e:
        return f"(no se pudo obtener: {e})"


def probar(url, metodo, headers):
    req = urllib.request.Request(url, method=metodo, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read(600) if metodo == "GET" else b""
    except urllib.error.HTTPError as e:
        cuerpo = b""
        try:
            cuerpo = e.read(600)
        except Exception:
            pass
        return e.code, dict(e.headers), cuerpo
    except Exception as e:
        return None, {}, str(e).encode()


def main():
    print("=" * 70)
    print("IP pública desde donde corre esta prueba:", ip_publica())
    print("=" * 70)

    for url in URLS:
        print(f"\n### {url}")
        for nombre, metodo, headers in VARIANTES:
            status, hdrs, cuerpo = probar(url, metodo, headers)
            print(f"\n  -> {nombre}: código {status}")
            hdrs_min = {k.lower(): v for k, v in hdrs.items()}
            for p in PISTAS:
                if p in hdrs_min:
                    valor = hdrs_min[p]
                    if p == "set-cookie":
                        valor = valor[:120]
                    print(f"     {p}: {valor}")
            if cuerpo and (status is None or status >= 400):
                texto = cuerpo.decode("utf-8", errors="replace").replace("\n", " ")
                print(f"     inicio de la respuesta: {texto[:400]}")

    print("\nListo. Copia todo este texto y pégamelo en el chat.")


if __name__ == "__main__":
    main()
