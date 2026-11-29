"""Búsqueda sobre los datos ya capturados (nunca se consulta una tienda en este momento).

1. Productos del catálogo que corresponden a los criterios. El texto (producto, modelo y
   atributos con números, como "55 pulgadas") se compara con el nombre del producto usando
   similitud de palabras (RapidFuzz, token_set_ratio). Los atributos descriptivos ("económica",
   "estudio") solo ayudan a ordenar: casi nunca están en el nombre y no deben descartar nada.
   La marca debe coincidir si el usuario la dio, salvo que el modelo identifique el producto:
   en "tarjeta RTX 4060 NVIDIA" el producto registrado puede ser de marca Gigabyte.
   Si el usuario dio un modelo, todas sus piezas deben estar en el producto: "iPhone 16 Pro Max" no
   es el "iPhone 16". Ante la duda se omite, y la consulta queda sin cobertura. Al revés, un modelo
   de dos o más piezas que está completo en el producto basta aunque las demás palabras difieran
   ("tableta Galaxy Tab A9+" frente a "Tablet Samsung Galaxy Tab A9+").
2. Ofertas vigentes de un producto: la última captura de cada oferta, solo de tiendas activas y
   solo si es reciente. Una oferta que dejó de capturarse no debe competir con un precio viejo.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.costo.motor import OfertaVigente
from app.interpretacion.esquema import CriteriosConsulta
from app.modelos import Captura, Oferta, Plataforma, Producto


PALABRAS_VACIAS = {"de", "del", "el", "la", "los", "las", "un", "una", "para", "con", "y"}


@dataclass(frozen=True)
class ProductoEncontrado:
    producto: Producto
    puntaje: float
    afinidad: float = 0  # parecido contando todos los atributos; solo sirve para ordenar
    # Números del nombre que la consulta no dijo ("2" en "Switch 2 Pro Controller" si se pidió el
    # "Switch Pro Controller"): suelen marcar otra versión, así que gana el que tenga menos
    numeros_de_mas: int = 0


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in sin_tildes if not unicodedata.combining(c))


def texto_de_busqueda(criterios: CriteriosConsulta) -> str:
    # Con letras y números ("55 pulgadas", "PS5"); una cantidad suelta ("2") no describe el producto
    atributos = [
        v for v in criterios.atributos.values() if any(c.isdigit() for c in v) and any(c.isalpha() for c in v)
    ]
    return _sin_palabras_vacias(" ".join(p for p in (_tipo_de_producto(criterios.producto), criterios.modelo, *atributos) if p))


def _tipo_de_producto(producto: str | None) -> str | None:
    """Quita "de videojuegos" cuando acompaña a otro producto: "control de videojuegos" es un control.

    Claude Haiku a veces lo agrega y esa palabra no está en la ficha del control, que quedaba por
    debajo del puntaje mínimo (prueba de los 55 productos, 29 de noviembre de 2026). Si el producto
    es el videojuego mismo, no se toca.
    """
    if not producto:
        return producto
    sin_complemento = re.sub(r"\s+(de|para)\s+videojuegos?\b", "", producto, flags=re.IGNORECASE).strip()
    return sin_complemento or producto


def _sin_palabras_vacias(texto: str) -> str:
    return " ".join(_singular(p) for p in _normalizar(texto).split() if p not in PALABRAS_VACIAS)


def _singular(palabra: str) -> str:
    """Singular aproximado, igual para la consulta y el producto: "controles" y "control" coinciden."""
    if len(palabra) > 4 and palabra.endswith("es") and palabra[-3] not in "aeiou":
        return palabra[:-2]
    if len(palabra) > 3 and palabra.endswith("s") and not palabra[-2].isdigit():
        return palabra[:-1]
    return palabra


def _piezas(texto: str) -> set[str]:
    """Letras y números por separado: "WH-1000XM5" -> {wh, 1000, xm, 5}; "Tune 520" está en "Tune 520BT"."""
    return set(re.findall(r"[a-z]+|[0-9]+", _sin_palabras_vacias(texto)))


def _modelo_contenido(criterios: CriteriosConsulta, texto_producto: str) -> bool:
    return not criterios.modelo or _piezas(criterios.modelo) <= _piezas(texto_producto)


def _marca_compatible(criterios: CriteriosConsulta, producto: Producto, texto_producto: str) -> bool:
    if not criterios.marca or not producto.marca or _normalizar(criterios.marca) == _normalizar(producto.marca):
        return True
    return bool(criterios.modelo) and _modelo_contenido(criterios, texto_producto)


def buscar_productos(sesion: Session, criterios: CriteriosConsulta, puntaje_minimo: int) -> list[ProductoEncontrado]:
    """Productos que corresponden a los criterios, del más parecido al menos parecido."""
    if not criterios.producto:
        return []
    consulta = texto_de_busqueda(criterios)
    encontrados = []
    todos_los_atributos = _sin_palabras_vacias(" ".join(criterios.atributos.values()))
    # Un modelo de una sola pieza ("5") no identifica nada por sí solo
    modelo_identifica = bool(criterios.modelo) and len(_piezas(criterios.modelo)) >= 2
    piezas_dichas = _piezas(" ".join([consulta, todos_los_atributos, criterios.marca or ""]))
    for producto in sesion.scalars(select(Producto)):
        texto_producto = _sin_palabras_vacias(" ".join(p for p in (producto.nombre_canonico, producto.modelo) if p))
        if not _marca_compatible(criterios, producto, texto_producto) or not _modelo_contenido(criterios, texto_producto):
            continue
        # Sin marca registrada (consolas, juegos), la marca dicha cuenta como una palabra más: "Xbox"
        texto = f"{consulta} {_normalizar(criterios.marca)}" if criterios.marca and not producto.marca else consulta
        puntaje = fuzz.token_set_ratio(texto, texto_producto)
        if puntaje >= puntaje_minimo or modelo_identifica:
            afinidad = fuzz.token_set_ratio(f"{texto} {todos_los_atributos}", texto_producto)
            numeros_de_mas = len({p for p in _piezas(producto.nombre_canonico) if p.isdigit()} - piezas_dichas)
            encontrados.append(ProductoEncontrado(producto, puntaje, afinidad, numeros_de_mas))
    return sorted(encontrados, key=lambda e: (-e.puntaje, -e.afinidad, e.numeros_de_mas, e.producto.nombre_canonico))


def ofertas_vigentes(sesion: Session, producto_id: int, dias_vigencia: int | None = None) -> list[OfertaVigente]:
    """Última captura de cada oferta del producto, en tiendas activas.

    Con dias_vigencia, omite las ofertas cuya última captura es más antigua que ese plazo.
    """
    limite = datetime.now(UTC) - timedelta(days=dias_vigencia) if dias_vigencia is not None else None
    filas = sesion.execute(
        select(Oferta, Plataforma.nombre, Captura)
        .join(Plataforma, Plataforma.id == Oferta.plataforma_id)
        .join(Captura, Captura.oferta_id == Oferta.id)
        .where(Oferta.producto_id == producto_id, Plataforma.activa)
        .ext(distinct_on(Oferta.id))
        .order_by(Oferta.id, Captura.capturado_en.desc())
    ).all()
    return [
        OfertaVigente(
            oferta_id=oferta.id,
            plataforma=plataforma,
            titulo=oferta.titulo_original,
            url=oferta.url_origen,
            vendedor=oferta.vendedor,
            precio_cop=captura.precio_cop,
            envio_cop=captura.envio_cop,
            dias_entrega=captura.dias_entrega,
            disponible=captura.disponible,
            capturado_en=captura.capturado_en,
        )
        for oferta, plataforma, captura in filas
        if limite is None or captura.capturado_en >= limite
    ]


def plataformas_activas(sesion: Session) -> list[Plataforma]:
    return list(sesion.scalars(select(Plataforma).where(Plataforma.activa).order_by(Plataforma.nombre)))
