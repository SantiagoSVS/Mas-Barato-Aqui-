"""Búsqueda sobre el catálogo real con los criterios que Claude Haiku 5.5 devolvió de verdad.

Cada caso viene de una consulta real probada el 5 de noviembre de 2026. Cinco de ellas decían
"sin cobertura" estando el producto en el catálogo. Aquí no se llama al modelo: los criterios
quedan escritos. Los precios son datos de prueba.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Configuracion, obtener_configuracion
from app.consultas.busqueda import buscar_productos
from app.consultas.servicio import resolver_consulta
from app.extraccion.catalogo import leer_catalogo
from app.interpretacion.esquema import CriteriosConsulta
from app.interpretacion.interprete import Interprete
from app.interpretacion.proveedor_falso import ProveedorFalso
from app.modelos import Captura, Oferta, Plataforma, Producto

PUNTAJE_MINIMO = Configuracion(database_url="postgresql+psycopg://x@localhost/x").busqueda_puntaje_minimo


@pytest.fixture
def catalogo(sesion: Session) -> Session:
    for p in leer_catalogo(obtener_configuracion().catalogo_path):
        sesion.add(Producto(nombre_canonico=p.nombre, categoria=p.categoria, marca=p.marca, modelo=p.modelo))
    sesion.flush()
    return sesion


def criterios(producto: str, marca: str | None = None, modelo: str | None = None, **atributos: str) -> CriteriosConsulta:
    return CriteriosConsulta(
        producto=producto, marca=marca, modelo=modelo, atributos=atributos, confianza=0.95, requiere_aclaracion=False
    )


def nombres(sesion: Session, c: CriteriosConsulta) -> list[str]:
    return [e.producto.nombre_canonico for e in buscar_productos(sesion, c, PUNTAJE_MINIMO)]


@pytest.mark.parametrize(
    ("consulta", "c", "esperado"),
    [
        ("audifonos jbl tune 520 baratos", criterios("audífonos", "JBL", "Tune 520", gama="económica"), "Audífonos JBL Tune 520BT"),
        ("consola xbox series s", criterios("consola de videojuegos", "Xbox", "Series S"), "Consola Xbox Series S 512 GB"),
        ("consola ps5", criterios("consola de videojuegos", None, "PS5"), "Consola Sony PlayStation 5 Slim Digital"),
        ("tarjeta de video rtx 4060", criterios("tarjeta de video", "NVIDIA", "RTX 4060"), "Tarjeta gráfica Gigabyte GeForce RTX 4060 8 GB"),
        ("busco un nintendo switch 2", criterios("consola", "Nintendo", "Switch 2"), "Consola Nintendo Switch 2"),
        ("celular samsung galaxy a36", criterios("celular", "Samsung", "Galaxy A36"), "Celular Samsung Galaxy A36 5G 256 GB 8 GB RAM"),
        ("un iphone 16 de 128 gigas", criterios("celular", "Apple", "iPhone 16", almacenamiento="128 GB"), "Celular Apple iPhone 16 128 GB"),
        ("macbook air m4", criterios("portátil", "Apple", "MacBook Air M4"), "Portátil Apple MacBook Air M4 13 pulgadas MW0W3"),
        ("televisor de 55 pulgadas lg", criterios("televisor", "LG", tamano="55 pulgadas"), "Televisor LG 55 pulgadas 4K 55UT8050"),
        ("monitor samsung de 27 pulgadas", criterios("monitor", "samsung", tamano="27 pulgadas"), "Monitor Samsung 27 pulgadas Odyssey G3"),
        ("procesador ryzen 7 5700x", criterios("procesador", "AMD", "Ryzen 7 5700X", serie="Ryzen 7", generacion="5000"), "Procesador AMD Ryzen 7 5700X"),
        ("disco ssd de 1 tb kingston", criterios("disco ssd", "Kingston", capacidad="1 TB"), "SSD Kingston NV3 1 TB NVMe"),
        ("juego de god of war para ps5", criterios("videojuego", None, "God of War", plataforma="PS5"), "Juego God of War Ragnarök PS5"),
        ("airpods baratos", criterios("audífonos inalámbricos", "Apple", gama="económica"), "Audífonos Apple AirPods 4"),
    ],
)
def test_una_consulta_real_encuentra_su_producto_primero(
    catalogo: Session, consulta: str, c: CriteriosConsulta, esperado: str
) -> None:
    assert nombres(catalogo, c)[0] == esperado, consulta


def test_un_atributo_descriptivo_no_descarta_productos(catalogo: Session) -> None:
    encontrados = nombres(catalogo, criterios("portátil", "Lenovo", uso="estudio"))
    assert len(encontrados) == 2
    assert all("Lenovo" in n for n in encontrados)


def test_todas_las_tablets_samsung_del_catalogo_aparecen(catalogo: Session) -> None:
    assert {"Samsung Galaxy Tab A11 128 GB", "Tablet Samsung Galaxy Tab A9+ 128 GB Wi-Fi"} <= set(
        nombres(catalogo, criterios("tablet", "Samsung"))
    )


def test_la_marca_sigue_filtrando_si_el_modelo_no_coincide(catalogo: Session) -> None:
    assert nombres(catalogo, criterios("audífonos", "Bose")) == []
    assert nombres(catalogo, criterios("celular", "Motorola", "Moto G56")) == []
    encontrados = nombres(catalogo, criterios("audífonos", "Sony"))
    assert encontrados and all("Sony" in n for n in encontrados)


def test_un_producto_fuera_del_catalogo_sigue_sin_cobertura(catalogo: Session) -> None:
    assert nombres(catalogo, criterios("nevera")) == []


@pytest.mark.parametrize(
    "c",
    [
        criterios("celular", "Apple", "iPhone 16 Pro Max", gama="alta"),  # prueba de Santiago, 18 nov 2026
        criterios("celular", "Samsung", "Galaxy S26 Ultra"),
        criterios("consola", "Sony", "PlayStation 5 Pro"),
        criterios("audífonos", "Sony", "WH-1000XM6"),
    ],
)
def test_un_modelo_que_no_esta_no_se_confunde_con_uno_parecido(catalogo: Session, c: CriteriosConsulta) -> None:
    assert nombres(catalogo, c) == []


def test_un_modelo_de_una_sola_pieza_no_basta_para_aceptar_un_producto(catalogo: Session) -> None:
    # "5" está en "Ryzen 5 5600", pero no identifica una consola
    assert "Procesador AMD Ryzen 5 5600" not in nombres(catalogo, criterios("consola de videojuegos", None, "5"))


@pytest.mark.parametrize(
    ("c", "esperado"),
    [
        (criterios("videojuego", None, "Call of Duty: Black Ops 6"), "Juego Call of Duty Black Ops 6 PS5"),
        (criterios("videojuego", None, "Marvel's Spider-Man 2"), "Juego Marvel's Spider-Man 2 PS5"),
        (criterios("audífonos", "Sony", "WH-1000XM5"), "Audífonos Sony WH-1000XM5"),
        (criterios("celular", "Samsung", "Galaxy A36 5G"), "Celular Samsung Galaxy A36 5G 256 GB 8 GB RAM"),
        (criterios("consola de videojuegos", "PlayStation", "5"), "Consola Sony PlayStation 5 Slim Digital"),
        # Criterios reales de Haiku: "tableta" y "CH520" bajaban el puntaje de palabras
        (criterios("audífonos", "Sony", "CH520"), "Audífonos Sony WH-CH520"),
        (criterios("tableta", None, "Galaxy Tab A9+"), "Tablet Samsung Galaxy Tab A9+ 128 GB Wi-Fi"),
        (criterios("tableta", "Lenovo", "Idea Tab"), "Tablet Lenovo Idea Tab 11 128 GB con Tab Pen"),
        (criterios("controles", plataforma="PS5", cantidad="2"), "Control Sony DualSense Edge PS5"),
        (criterios("audífono", "JBL"), "Audífonos JBL Tune 520BT"),
        # Criterios reales de Haiku del 29 de noviembre de 2026: daba "sin cobertura"
        (criterios("control de videojuegos", "Xbox", conectividad="inalámbrico", compatibilidad="Xbox Series X|S"), "Control Xbox Series X|S inalámbrico"),
        # Prueba del 29 de noviembre de 2026: llevaba al control de Switch 2
        (criterios("control", "Nintendo", "Switch Pro Controller", consola="Nintendo Switch"), "Control Nintendo Switch Pro Controller"),
        (criterios("control", "Nintendo", "Switch 2 Pro Controller"), "Control Nintendo Switch 2 Pro Controller"),
    ],
)
def test_un_modelo_escrito_distinto_sigue_encontrando_su_producto(
    catalogo: Session, c: CriteriosConsulta, esperado: str
) -> None:
    assert nombres(catalogo, c)[0] == esperado


def capturar(
    sesion: Session, nombre: str, precio: int, tienda: str = "Mercado Libre", envio: int | None = 0, disponible: bool = True
) -> None:
    plataforma = sesion.scalar(select(Plataforma).where(Plataforma.nombre == tienda))
    producto = sesion.scalar(select(Producto).where(Producto.nombre_canonico == nombre))
    oferta = Oferta(plataforma=plataforma, producto=producto, titulo_original=nombre, url_origen=f"https://ejemplo/{nombre}")
    sesion.add(oferta)
    sesion.add(
        Captura(
            oferta=oferta, capturado_en=datetime(2026, 11, 5, tzinfo=UTC), precio_cop=precio, envio_cop=envio,
            dias_entrega=2 if envio is not None else None, disponible=disponible,
        )
    )
    sesion.flush()


def consultar_audifonos_sony(sesion: Session, presupuesto: int | None):
    return resolver_consulta(
        sesion,
        Interprete(ProveedorFalso(), 0.5),
        "audífonos Sony",
        None,
        Configuracion(database_url="postgresql+psycopg://x@localhost/x"),
        criterios("audífonos", "Sony").model_copy(update={"precio_max_cop": presupuesto}),
    )


def test_entre_empatados_muestra_primero_el_mas_barato(catalogo: Session) -> None:
    capturar(catalogo, "Audífonos Sony WH-1000XM5", 900_000)
    capturar(catalogo, "Audífonos Sony WH-CH520", 280_000)

    for presupuesto in (None, 400_000, 100_000):
        respuesta = consultar_audifonos_sony(catalogo, presupuesto)
        assert respuesta.comparacion.producto.nombre == "Audífonos Sony WH-CH520"
        assert [p.nombre for p in respuesta.otros_productos] == ["Audífonos Sony WH-1000XM5"]


def test_controles_de_ps5_sin_mezclar_otra_consola_por_la_cantidad(catalogo: Session) -> None:
    c = criterios("control", plataforma="PS5", cantidad="2", gama="económica")
    assert set(nombres(catalogo, c)) == {"Control Sony DualSense PS5", "Control Sony DualSense Edge PS5"}


def test_control_de_ps5_barato_muestra_primero_el_estandar(catalogo: Session) -> None:
    capturar(catalogo, "Control Sony DualSense Edge PS5", 969_900)
    capturar(catalogo, "Control Sony DualSense PS5", 235_173)
    c = criterios("control", plataforma="PS5", cantidad="2", gama="económica")

    respuesta = resolver_consulta(
        catalogo, Interprete(ProveedorFalso(), 0.5), "2 controles de ps5 baratos", None,
        Configuracion(database_url="postgresql+psycopg://x@localhost/x"), c,
    )

    assert respuesta.comparacion.producto.nombre == "Control Sony DualSense PS5"


def test_sin_costo_total_conocido_muestra_primero_el_de_menor_precio(catalogo: Session) -> None:
    # Pasó el 27 de noviembre de 2026: Mercado Libre no respondía y solo quedaban ofertas de
    # Falabella con envío por confirmar; se mostraban los audífonos de $949.900 con presupuesto de 400 mil
    capturar(catalogo, "Audífonos Sony WH-1000XM5", 949_900, tienda="Falabella", envio=None)
    capturar(catalogo, "Audífonos Sony WH-CH520", 149_900, tienda="Falabella", envio=None)

    respuesta = consultar_audifonos_sony(catalogo, 400_000)

    comparacion = respuesta.comparacion
    assert comparacion.producto.nombre == "Audífonos Sony WH-CH520"
    # Sin envío conocido se recomienda por precio y se avisa
    assert comparacion.recomendada_por_precio is True
    assert comparacion.recomendada.precio_cop == 149_900 and comparacion.recomendada.costo_total_cop is None
    assert any("recomendamos la de menor precio" in aviso for aviso in comparacion.avisos)


def test_un_producto_agotado_lo_dice_en_vez_de_decir_que_no_hay_precios(catalogo: Session) -> None:
    capturar(catalogo, "Audífonos Sony WH-1000XM5", 949_900, tienda="Falabella", envio=None, disponible=False)

    respuesta = resolver_consulta(
        catalogo, Interprete(ProveedorFalso(), 0.5), "audífonos sony wh-1000xm5", None,
        Configuracion(database_url="postgresql+psycopg://x@localhost/x"),
        criterios("audífonos", "Sony", "WH-1000XM5"),
    )

    assert respuesta.comparacion.recomendada is None
    assert "Está agotado en Falabella según la última captura. Intenta de nuevo más tarde." in respuesta.comparacion.avisos


def test_un_numero_de_version_no_pedido_no_gana_por_ser_mas_barato(catalogo: Session) -> None:
    # El de Switch 2 más barato no debe reemplazar al de Switch que se pidió
    capturar(catalogo, "Control Nintendo Switch 2 Pro Controller", 199_900)
    capturar(catalogo, "Control Nintendo Switch Pro Controller", 287_900)

    respuesta = resolver_consulta(
        catalogo, Interprete(ProveedorFalso(), 0.5), "Control Nintendo Switch Pro Controller", None,
        Configuracion(database_url="postgresql+psycopg://x@localhost/x"),
        criterios("control", "Nintendo", "Switch Pro Controller", consola="Nintendo Switch"),
    )

    assert respuesta.comparacion.producto.nombre == "Control Nintendo Switch Pro Controller"
