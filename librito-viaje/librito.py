#!/usr/bin/env python3
"""
Librito de viaje con QRs.

  python librito.py generar [--red tron] [--solo parada-0]
  python librito.py construir --url https://TU-SITIO.netlify.app/pagina.html

Garantías:
  * La frase semilla / clave privada solo existe en memoria: no se imprime ni se escribe en disco.
  * La respuesta se pide con getpass (sin eco) y no se guarda.
  * Se cifra con AES-256-GCM; la llave sale de Argon2id(respuesta + llave del QR, salt único).
  * Nunca se sobrescribe una parada ya generada (podría estar fondeada).
"""
import argparse
import base64
import csv
import getpass
import html
import json
import re
import secrets
import sys
import unicodedata
from pathlib import Path

from argon2.low_level import Type, hash_secret_raw
from bip_utils import (Bip39MnemonicGenerator, Bip39SeedGenerator, Bip44,
                       Bip44Changes, Bip44Coins)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AQUI = Path(__file__).resolve().parent
SALIDA = AQUI / "salida"
EXPORT = SALIDA / "paradas.json"          # export pedido (sin secretos)
PRIVADO = SALIDA / "PRIVADO_llaves_qr.csv"  # llaves de QR + direcciones: NO publicar
URL_TXT = SALIDA / "url.txt"
PUBLICAR = SALIDA / "publicar"
QR_DIR = SALIDA / "qr"
VENDOR_JS = AQUI / "vendor" / "hash-wasm-argon2-4.13.0.umd.min.js"
PLANTILLA = AQUI / "plantilla.html"

# Argon2id: 128 MiB, 3 pasadas, 1 hilo. Se guarda en el JSON, la página usa lo mismo.
KDF_DEFAULT = {"alg": "argon2id", "m_kib": 128 * 1024, "t": 3, "p": 1}
VERSION = "librito-v1"


# ---------------------------------------------------------------- utilidades
def normalizar(texto: str) -> str:
    """minúsculas, sin tildes/diacríticos, sin espacios. Idéntica a la de la página."""
    s = unicodedata.normalize("NFD", texto)
    s = "".join(c for c in s if not unicodedata.category(c).startswith("M"))
    s = s.lower()
    return re.sub(r"\s+", "", s)


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def password_bytes(respuesta_norm: str, llave_qr: str) -> bytes:
    return f"{VERSION}|{llave_qr}|{respuesta_norm}".encode("utf-8")


def derivar_llave(respuesta_norm: str, llave_qr: str, salt: bytes, kdf: dict) -> bytes:
    return hash_secret_raw(
        secret=password_bytes(respuesta_norm, llave_qr), salt=salt,
        time_cost=kdf["t"], memory_cost=kdf["m_kib"], parallelism=kdf["p"],
        hash_len=32, type=Type.ID, version=19)


B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
TRON_2DO = "ABCDEFGHJKLMNPQRSTUVWXY"   # 2º carácter posible en TRON (Z y 9 son rarísimos)


MAX_INTENTOS = {"frase": 3e8, "clave": 3e9}   # ~1 día / ~unas horas; más allá no se permite
VELOCIDAD = {"frase": 500, "clave": 50_000}      # intentos/s por núcleo, aproximado
N_SECP = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def nueva_wallet(red: str, prefijo: str = "", mayus: bool = True, sufijo: str = "",
                 formato: str = "frase"):
    """Devuelve (secreto, dirección). secreto = 12 palabras o clave privada hex (solo TRON)."""
    if prefijo or sufijo:
        return buscar_patron(red, prefijo, sufijo, mayus, formato)
    if formato == "clave":
        clave = (secrets.randbelow(N_SECP - 1) + 1).to_bytes(32, "big").hex()
        return clave, direccion_de_secreto(clave, red, formato)
    frase = str(Bip39MnemonicGenerator().FromEntropy(secrets.token_bytes(16)))  # 12 palabras
    return frase, direccion_de(frase, red)


def direccion_de_secreto(secreto: str, red: str, formato: str) -> str:
    if formato == "frase":
        return direccion_de(secreto, red)
    from bip_utils import Secp256k1PrivateKey, TrxAddrEncoder
    return TrxAddrEncoder.EncodeKey(Secp256k1PrivateKey.FromBytes(bytes.fromhex(secreto)).PublicKey())


def _tron_de_pub(pub) -> str:
    """Dirección TRON desde una clave pública de coincurve (rápido, sin bip_utils)."""
    import hashlib
    from Crypto.Hash import keccak
    raw = b"\x41" + keccak.new(digest_bits=256, data=pub.format(False)[1:]).digest()[-20:]
    raw += hashlib.sha256(hashlib.sha256(raw).digest()).digest()[:4]
    n, out = int.from_bytes(raw, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out


def coincide(direccion: str, prefijo: str, sufijo: str, mayus: bool) -> bool:
    if mayus:
        return direccion.startswith(prefijo) and direccion.endswith(sufijo)
    # 'T' y el 2º carácter (siempre mayúscula en TRON) exactos; el resto sin distinguir.
    fin = direccion[len(direccion) - len(sufijo):] if sufijo else ""
    return (direccion[:2] == prefijo[:2] and
            direccion[2:len(prefijo)].lower() == prefijo[2:].lower() and
            fin.lower() == sufijo.lower())


def validar_patron(red: str, prefijo: str, sufijo: str, mayus: bool = True,
                   formato: str = "frase") -> str | None:
    if formato == "clave" and red != "tron":
        return "El formato «clave» solo está disponible para TRON."
    for parte in (prefijo, sufijo):
        malos = [c for c in parte if c not in B58]
        if malos:
            return f"«{parte}»: {malos} no existen en direcciones (no hay 0, O, I ni l minúscula)."
    if red == "tron" and prefijo:
        if prefijo[0] != "T":
            return f"«{prefijo}»: en TRON toda dirección empieza por T."
        if len(prefijo) > 1 and prefijo[1] not in TRON_2DO:
            return (f"«{prefijo}»: en TRON el 2º carácter solo puede ser una mayúscula "
                    f"A–Y (sin I ni O). Prueba «T{prefijo[1].upper()}{prefijo[2:]}».")
    n = intentos_esperados(red, prefijo, sufijo, mayus)
    if n > MAX_INTENTOS[formato]:
        return (f"«{prefijo}…{sufijo}»: ~{n:,.0f} intentos, demasiado con formato «{formato}». "
                f"Acorta el prefijo o el sufijo" + (" o usa --formato clave." if formato == "frase" else "."))
    return None


def intentos_esperados(red: str, prefijo: str, sufijo: str = "", mayus: bool = True) -> int:
    def letra(c):
        return 58 if (mayus or c.lower() == c.upper()) else 58 / 2  # 2 = mayúsc. o minúsc.
    n = 1
    for i, c in enumerate(prefijo):
        if red == "tron" and i == 0:
            continue
        if red == "tron" and i == 1:
            n *= len(TRON_2DO)
        else:
            n *= 58 if i < 2 else letra(c)
    for c in sufijo:
        n *= letra(c)
    return int(n)


def _buscar_lote(args):
    """Trabajador (12 palabras): prueba `n` frases nuevas; devuelve la que encaje o None."""
    red, prefijo, sufijo, mayus, n = args
    for _ in range(n):
        frase = str(Bip39MnemonicGenerator().FromEntropy(secrets.token_bytes(16)))
        d = direccion_de(frase, red)
        if coincide(d, prefijo, sufijo, mayus):
            return frase, d
    return None


def _buscar_lote_clave(args):
    """Trabajador (clave privada TRON): parte de una clave aleatoria k y recorre k, k+1, …
    sumando G a la clave pública (mucho más rápido que generar cada clave desde cero)."""
    from coincurve import PrivateKey, PublicKey
    _red, prefijo, sufijo, mayus, n = args
    k = secrets.randbelow(N_SECP - 1 - n) + 1
    P = PrivateKey(k.to_bytes(32, "big")).public_key
    G = PrivateKey((1).to_bytes(32, "big")).public_key
    for i in range(n):
        d = _tron_de_pub(P)
        if coincide(d, prefijo, sufijo, mayus):
            return (k + i).to_bytes(32, "big").hex(), d
        P = PublicKey.combine_keys([P, G])
    return None


def buscar_patron(red: str, prefijo: str, sufijo: str, mayus: bool, formato: str = "frase"):
    import multiprocessing as mp
    import os
    import time
    nucleos = max(1, (os.cpu_count() or 2) - 1)
    lote = 500 if formato == "frase" else 50_000
    trabajador = _buscar_lote if formato == "frase" else _buscar_lote_clave
    esperados = intentos_esperados(red, prefijo, sufijo, mayus)
    print(f"  Buscando dirección «{prefijo or 'T'}…{sufijo}» "
          f"({'exacto' if mayus else 'sin distinguir mayúsculas'}) con {nucleos} núcleos; "
          f"~{esperados:,} intentos de media.")
    t0, hechos = time.time(), 0
    with mp.Pool(nucleos) as pool:
        while True:
            res = pool.map(trabajador, [(red, prefijo, sufijo, mayus, lote)] * nucleos)
            hechos += lote * nucleos
            hallado = next((r for r in res if r), None)
            if hallado:
                print(f"\n  ¡Encontrada tras {hechos:,} intentos en {time.time() - t0:.0f} s!")
                secreto, d = hallado
                assert direccion_de_secreto(secreto, red, formato) == d   # doble comprobación
                return hallado
            vel = hechos / (time.time() - t0)
            m = esperados / vel / 60
            media = f"{m:,.0f} min" if m < 90 else f"{m / 60:,.1f} h"
            print(f"\r  {hechos:,} intentos · {vel:,.0f}/s · media estimada {media} "
                  f"(puede tardar 2–3× más)   ", end="", flush=True)


def direccion_de(frase: str, red: str) -> str:
    seed = Bip39SeedGenerator(frase).Generate()
    if red == "solana":   # m/44'/501'/0'/0'
        ctx = Bip44.FromSeed(seed, Bip44Coins.SOLANA).Purpose().Coin().Account(0) \
            .Change(Bip44Changes.CHAIN_EXT)
    else:                 # m/44'/195'/0'/0/0
        ctx = Bip44.FromSeed(seed, Bip44Coins.TRON).Purpose().Coin().Account(0) \
            .Change(Bip44Changes.CHAIN_EXT).AddressIndex(0)
    return ctx.PublicKey().ToAddress()


def sobres_de(p: dict) -> list:
    """Sobres de una parada. Formato nuevo: claves "dinero" y "viaje".
    Formato antiguo (pregunta/mensaje sueltos) = un único sobre con dinero y mensaje."""
    if "dinero" in p or "viaje" in p:
        out = []
        if "dinero" in p:
            out.append(dict(p["dinero"], tipo="dinero"))
        if "viaje" in p:
            out.append(dict(p["viaje"], tipo="viaje"))
        return out
    return [{"tipo": "dinero", "pregunta": p["pregunta"], "mensaje": p.get("mensaje", "")}]


def validar_sobre(pid: str, s: dict) -> str | None:
    ops = s.get("opciones")
    if ops is None:
        return None
    if not (2 <= len(ops) <= 4):
        return f"{pid}/{s['tipo']}: pon entre 2 y 4 opciones."
    if len({normalizar(o) for o in ops}) != len(ops):
        return f"{pid}/{s['tipo']}: hay opciones que quedan iguales tras normalizar."
    return None


def pedir_respuesta(parada: dict, sobre: dict) -> str:
    print(f"\n=== {parada['id']} · {parada['ciudad']} · sobre «{sobre['tipo']}» ===")
    print(f"Pregunta: {sobre['pregunta']}")
    ops = sobre.get("opciones")
    if ops:
        for i, o in enumerate(ops, 1):
            print(f"  {i}. {o}")
    while True:
        if ops:
            r1 = getpass.getpass(f"Número de la opción correcta (1–{len(ops)}, no se verá): ").strip()
            r2 = getpass.getpass("Repítelo: ").strip()
            if r1 != r2 or not r1.isdigit() or not 1 <= int(r1) <= len(ops):
                print("  No válido o no coinciden. Otra vez.")
                continue
            print("  OK.")
            return normalizar(ops[int(r1) - 1])
        r1 = normalizar(getpass.getpass("Respuesta (no se verá al escribir): "))
        if not r1:
            print("  La respuesta quedó vacía tras normalizar. Otra vez.")
            continue
        r2 = normalizar(getpass.getpass("Repite la respuesta: "))
        if r1 != r2:
            print("  No coinciden (tras normalizar). Otra vez.")
            continue
        if len(r1) < 4:
            print(f"  Aviso: solo {len(r1)} caracteres; es fácil de adivinar.")
        print(f"  OK ({len(r1)} caracteres tras normalizar).")
        return r1


def cifrar(respuesta: str, llave_qr: str, kdf: dict, contenido: dict, aad: bytes) -> dict:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    datos = json.dumps(contenido, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(derivar_llave(respuesta, llave_qr, salt, kdf)).encrypt(nonce, datos, aad)
    # Autoverificación: re-derivar y descifrar antes de dar nada por bueno.
    prueba = json.loads(AESGCM(derivar_llave(respuesta, llave_qr, salt, kdf)).decrypt(nonce, ct, aad))
    assert prueba == contenido
    return {"salt": b64(salt), "nonce": b64(nonce), "ciphertext": b64(ct)}


def cargar_json(p: Path, defecto):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else defecto


def leer_privado() -> dict:
    if not PRIVADO.exists():
        return {}
    with PRIVADO.open(encoding="utf-8", newline="") as f:
        return {fila["id"]: fila for fila in csv.DictReader(f)}


def escribir_privado(filas: dict):
    with PRIVADO.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "ciudad", "red", "direccion", "llave_qr"])
        w.writeheader()
        for fila in filas.values():
            w.writerow(fila)


# ---------------------------------------------------------------- generar
def cmd_generar(a):
    config = cargar_json(Path(a.config), None)
    if config is None:
        sys.exit(f"No existe {a.config}. Copia mis_paradas.ejemplo.json como mis_paradas.json.")
    paradas = config["paradas"]
    if a.solo:
        paradas = [p for p in paradas if p["id"] in a.solo]
        if not paradas:
            sys.exit("Ninguna parada coincide con --solo.")

    SALIDA.mkdir(exist_ok=True)
    export = cargar_json(EXPORT, {"version": VERSION, "paradas": []})
    ya = {p["id"] for p in export["paradas"]}
    privado = leer_privado()
    kdf = dict(KDF_DEFAULT, m_kib=a.memoria_mib * 1024)

    def mayus_de(p):
        return not (a.sin_mayusculas or p.get("sin_mayusculas", False))

    errores = [e for p in paradas if p["id"] not in ya
               for e in [validar_patron(a.red, p.get("prefijo", ""), p.get("sufijo", ""),
                                        mayus_de(p), a.formato)]
               + [validar_sobre(p["id"], so) for so in sobres_de(p)] if e]
    if errores:
        sys.exit("Errores en mis_paradas.json:\n  " + "\n  ".join(errores))

    print(f"Formato: {'clave privada' if a.formato == 'clave' else '12 palabras'} · ", end="")
    print(f"Red: {a.red.upper()} · Argon2id m={a.memoria_mib} MiB t={kdf['t']} p={kdf['p']}")
    for p in paradas:
        if p["id"] in ya:
            print(f"\n{p['id']} ({p['ciudad']}) ya existe: se OMITE (podría estar fondeada).")
            continue
        sobres = sobres_de(p)
        respuestas = [pedir_respuesta(p, so) for so in sobres]
        llave_qr = b64url(secrets.token_bytes(16))
        direccion, publicos = "", []
        for so, resp in zip(sobres, respuestas):
            contenido = {"mensaje": so.get("mensaje", ""), "ciudad": p["ciudad"]}
            if so.get("imperdibles"):
                contenido["imperdibles"] = so["imperdibles"]
            if so["tipo"] == "dinero":
                secreto, direccion = nueva_wallet(a.red, p.get("prefijo", ""), mayus_de(p),
                                                  p.get("sufijo", ""), a.formato)
                assert direccion_de_secreto(secreto, a.red, a.formato) == direccion
                contenido.update({"red": a.red, a.formato: secreto, "direccion": direccion,
                                  "prefijo": p.get("prefijo", ""), "sufijo": p.get("sufijo", ""),
                                  "monto_usd": p.get("monto_usd")})
                del secreto
            cif = cifrar(resp, llave_qr, kdf, contenido, f"{p['id']}|{so['tipo']}".encode())
            del contenido
            pub = {"tipo": so["tipo"], "pregunta": so["pregunta"], **cif}
            for extra in ("opciones", "titulo", "subtitulo"):
                if so.get(extra):
                    pub[extra] = so[extra]
            publicos.append(pub)
        del respuestas

        export["paradas"].append({
            "id": p["id"], "ciudad": p["ciudad"], "red": a.red, "kdf": kdf, "llave_qr": True,
            "sobres": publicos, "direccion": direccion, "monto_usd": p.get("monto_usd"),
            "lema": p.get("lema", ""), "escena": p.get("escena", ""),
        })
        privado[p["id"]] = {"id": p["id"], "ciudad": p["ciudad"], "red": a.red,
                            "direccion": direccion, "llave_qr": llave_qr}
        # Guardar tras cada parada, así un Ctrl+C no pierde nada ya creado.
        EXPORT.write_text(json.dumps(export, ensure_ascii=False, indent=2), encoding="utf-8")
        escribir_privado(privado)
        print(f"  Cifrada y verificada." + (f" Dirección para fondear: {direccion}" if direccion else ""))

    construir(URL_TXT.read_text().strip() if URL_TXT.exists() else None)


# ---------------------------------------------------------------- construir
def cmd_construir(a):
    if a.url:
        SALIDA.mkdir(exist_ok=True)
        URL_TXT.write_text(a.url.strip())
    construir(URL_TXT.read_text().strip() if URL_TXT.exists() else None)


def construir(url):
    export = cargar_json(EXPORT, None)
    if not export or not export["paradas"]:
        print("\nAún no hay paradas generadas.")
        return
    privado = leer_privado()

    # Página: un solo HTML con librería y datos embebidos. Sin direcciones (van cifradas).
    # Los lemas (texto público bajo el nombre de la ciudad) se pueden editar sin regenerar.
    config = cargar_json(AQUI / "mis_paradas.json", {"paradas": []})
    conf = {c["id"]: c for c in config.get("paradas", [])}
    for p in export["paradas"]:
        for campo in ("lema", "escena"):     # textos públicos: se pueden cambiar sin regenerar
            p[campo] = conf.get(p["id"], {}).get(campo) or p.get(campo, "")
    publico = [{k: p.get(k, "") for k in ("id", "ciudad", "lema", "escena", "red", "kdf", "llave_qr", "sobres")}
               for p in export["paradas"]]
    datos = json.dumps({"version": VERSION, "paradas": publico}, ensure_ascii=False)
    datos = datos.replace("</", "<\\/")
    pagina = PLANTILLA.read_text(encoding="utf-8")
    pagina = pagina.replace("/*__ARGON2__*/", VENDOR_JS.read_text(encoding="utf-8"))
    pagina = pagina.replace("/*__DATOS__*/null", datos)
    PUBLICAR.mkdir(parents=True, exist_ok=True)
    (PUBLICAR / "pagina.html").write_text(pagina, encoding="utf-8")
    (PUBLICAR / "index.html").write_text(pagina, encoding="utf-8")   # sin QR = portada
    print(f"\nPágina lista: {PUBLICAR / 'pagina.html'}")

    if not url:
        print("Sin URL todavía: corre  python librito.py construir --url https://.../pagina.html"
              "  para crear los QR.")
    else:
        crear_qrs(url, export["paradas"], privado)

    print("\nDirecciones para fondear (también en salida/PRIVADO_llaves_qr.csv):")
    for p in export["paradas"]:
        if p["direccion"]:
            monto = f"{p['monto_usd']} USDT" if p.get("monto_usd") else ""
            print(f"  {p['id']:<10} {p['ciudad']:<12} {monto:>9}  {p['direccion']}")
    total = sum(p.get("monto_usd") or 0 for p in export["paradas"])
    if total:
        print(f"  Total USDT: {total}  (+ TRX para comisiones en cada wallet)")


# La misma bici de cicloviaje de la página, para la hoja de impresión.
BICI_SVG = (
    '<g fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
    '<circle cx="-18" cy="-9" r="9"/><circle cx="18" cy="-9" r="9"/>'
    '<path d="M-18-9 L-6-24 H12 L18-9 M-6-24 L0-9 L12-24 M0-9 H-18 M-6-24 L-8-29 M-12-29 H-4 M12-24 L14-31 L19-31"/>'
    '<path d="M-28-23 H-9 M-26-23 L-18-9 M-12-23 L-18-9" stroke-width="1.6"/>'
    '<path d="M-8-30 L4-41 L13-31 M4-41 L-1-24 L2-13" stroke-width="2.6"/></g>'
    '<g fill="currentColor"><rect x="-30" y="-22" width="13" height="13" rx="3" opacity=".9"/>'
    '<rect x="-28" y="-29.5" width="16" height="6" rx="3" opacity=".75"/><rect x="15" y="-21" width="8" height="10" rx="2.5" opacity=".85"/>'
    '<rect x="14" y="-36" width="8" height="6" rx="2" opacity=".85"/><circle cx="7" cy="-46" r="4"/></g>')


def crear_qrs(url, paradas, privado):
    import qrcode
    QR_DIR.mkdir(parents=True, exist_ok=True)
    tarjetas = []
    for p in paradas:
        llave = privado.get(p["id"], {}).get("llave_qr")
        if not llave:
            print(f"  ¡Falta la llave QR de {p['id']} en {PRIVADO.name}! No se crea su QR.")
            continue
        enlace = f"{url.split('#')[0]}#{p['id']}&k={llave}"
        img = qrcode.make(enlace, error_correction=qrcode.constants.ERROR_CORRECT_M,
                          box_size=10, border=4)
        archivo = QR_DIR / f"{p['id']}.png"
        img.save(archivo)
        tarjetas.append((p, base64.b64encode(archivo.read_bytes()).decode()))
    total = sum(1 for p, _ in tarjetas if p["id"] != "parada-0")
    def tarjeta(p, img):
        n = int(p["id"].split("-")[1])
        sello = "Parada de prueba" if n == 0 else f"Parada {n:02d} de {total}"
        lema = f'<p class="lema">{html.escape(p.get("lema", ""))}</p>' if p.get("lema") else ""
        return (f'<section class="hoja"><div class="marco"><div class="cinta"><span class="bandera"><i></i><i></i><i></i></span>'
                f'Librito de viaje</div><div class="sello">{sello}</div><h2>{html.escape(p["ciudad"])}</h2>{lema}'
                f'<div class="qr"><img src="data:image/png;base64,{img}" alt=""></div>'
                f'<p class="pista">Escanéame con la cámara del celular</p>'
                f'<svg class="ruta" viewBox="0 0 300 40"><path d="M0 30 Q75 14 150 26 T300 22" fill="none" stroke="#40916c" '
                f'stroke-width="2" stroke-dasharray="4 6" stroke-linecap="round"/><g transform="translate(150 26) scale(.5)" '
                f'style="color:#1b4332">{BICI_SVG}</g></svg>'
                f'<p class="sobres">💰 Tu regalo &nbsp;·&nbsp; ✉️ Carta de {html.escape(p["ciudad"])}</p></div></section>')
    estilos = """
      @page { size: A5; margin: 0; }
      * { box-sizing: border-box; }
      body { margin: 0; background: #e3ecdb; font-family: "Iowan Old Style", Palatino, Georgia, serif; color: #1c2a22; }
      .hoja { width: 148mm; height: 210mm; margin: 8mm auto; padding: 10mm; background: #f6faf0; page-break-after: always;
              box-shadow: 0 4px 18px rgba(0,0,0,.15); }
      .marco { height: 100%; border: 1.2mm double #2d6a4f; border-radius: 4mm; padding: 9mm 8mm; text-align: center;
               display: flex; flex-direction: column; align-items: center; }
      .cinta { font: 600 8pt system-ui, sans-serif; letter-spacing: .2em; text-transform: uppercase; color: #6f8a77; }
      .bandera { display: inline-flex; flex-direction: column; width: 6mm; height: 4mm; margin-right: 2mm; vertical-align: -0.6mm; }
      .bandera i { display: block; } .bandera i:nth-child(1) { flex: 2; background: #f5c400; }
      .bandera i:nth-child(2) { flex: 1; background: #0b4ea2; } .bandera i:nth-child(3) { flex: 1; background: #d52b1e; }
      .sello { margin-top: 8mm; transform: rotate(-4deg); border: 0.8mm double #2d6a4f; color: #2d6a4f; border-radius: 2mm;
               padding: 1mm 3mm; font: 700 9pt system-ui, sans-serif; letter-spacing: .22em; text-transform: uppercase; }
      h2 { font-size: 30pt; margin: 5mm 0 1mm; }
      .lema { font-style: italic; color: #44584b; margin: 0; font-size: 11pt; }
      .qr { margin: auto 0; padding: 4mm; background: #fff; border-radius: 3mm; box-shadow: 0 0 0 0.4mm #c7dbc6; }
      .qr img { display: block; width: 62mm; height: 62mm; image-rendering: pixelated; }
      .pista { font: 10pt system-ui, sans-serif; color: #44584b; margin: 0 0 2mm; }
      .ruta { width: 100%; height: 14mm; margin: 1mm 0 2mm; }
      .sobres { font: 9pt system-ui, sans-serif; color: #6f8a77; margin: 0; }
      @media print { body { background: none; } .hoja { margin: 0; box-shadow: none; } }
      * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
    """
    (QR_DIR / "imprimir.html").write_text(
        '<!doctype html><html lang="es"><meta charset="utf-8"><title>QRs para imprimir</title>'
        f"<style>{estilos}</style>" + "".join(tarjeta(p, img) for p, img in tarjetas), encoding="utf-8")
    print(f"QRs: {QR_DIR} (imprime {QR_DIR / 'imprimir.html'}). Contienen la llave: trátalos como secretos.")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Librito de viaje con QRs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generar", help="crea wallets nuevas y las cifra")
    g.add_argument("--red", choices=["solana", "tron"], default="tron")
    g.add_argument("--config", default=str(AQUI / "mis_paradas.json"))
    g.add_argument("--solo", nargs="+", help="ids a generar, p.ej. parada-0")
    g.add_argument("--memoria-mib", type=int, default=128,
                   help="memoria de Argon2id (por defecto 128; baja a 64 si un móvil viejo falla)")
    g.add_argument("--formato", choices=["clave", "frase"], default="frase",
                   help="frase = 12 palabras; clave = clave privada (solo TRON, ~100× más rápido con prefijos)")
    g.add_argument("--sin-mayusculas", action="store_true",
                   help="el prefijo (desde el 3er carácter) vale en mayúscula o minúscula: mucho más rápido")
    g.set_defaults(f=cmd_generar)
    c = sub.add_parser("construir", help="regenera página y QRs (no toca wallets)")
    c.add_argument("--url", help="URL pública de pagina.html")
    c.set_defaults(f=cmd_construir)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
