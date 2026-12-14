"""Definición de un informe en YAML: de dónde leer, qué columnas, qué indicadores, gráficos, envío y horario.

Se valida todo al cargar y los errores dicen qué campo corregir (el YAML lo edita Mark o el cliente).
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .correo import es_de_ejemplo
from .formato import normalizar_encabezado
from .periodos import TIPOS

TIPOS_COLUMNA = ("fecha", "monto", "numero", "texto")
OPERACIONES = ("suma", "contar", "promedio", "contar_distintos", "maximo", "minimo")
FORMATOS = ("monto", "monto_entero", "entero", "numero", "porcentaje")
OPERADORES = ("igual", "distinto", "en", "no_en", "mayor", "mayor_igual", "menor", "menor_igual", "vacio",
              "no_vacio")
DIAS_SEMANA = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
_ID = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_EMAIL = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")


class ErrorDefinicion(ValueError):
    pass


@dataclass
class Columna:
    nombre: str          # nombre interno (se usa en indicadores)
    origen: str          # encabezado en el archivo/planilla/consulta del cliente
    tipo: str = "texto"
    obligatoria: bool = False


@dataclass
class Filtro:
    columna: str
    operador: str
    valor: Any = None


@dataclass
class Indicador:
    id: str
    titulo: str
    operacion: str = "suma"            # o "division"
    columna: str | None = None
    formato: str = "numero"
    comparar: bool = True
    filtros: list[Filtro] = field(default_factory=list)
    numerador: str | None = None       # para division: ids de otros indicadores
    denominador: str | None = None
    por_cien: bool = False


@dataclass
class Tabla:
    id: str
    titulo: str
    tipo: str = "ranking"              # ranking (agrupa por una columna) | serie (agrupa por fecha)
    agrupar_por: str | None = None
    agrupar_fecha: str = "dia"         # para serie: dia | semana | mes
    operacion: str = "suma"
    columna: str | None = None
    formato: str = "numero"
    limite: int = 10
    orden: str = "desc"
    comparar: bool = True
    filtros: list[Filtro] = field(default_factory=list)


@dataclass
class Grafico:
    tabla: str
    tipo: str = "barras"               # barras | barras_h | linea
    titulo: str | None = None


@dataclass
class Fuente:
    tipo: str                          # csv | excel | sheets | sql
    ruta: str | None = None
    hoja: str | None = None
    fila_encabezado: int = 1
    encoding: str | None = None        # csv: si no se indica se prueba utf-8-sig y después cp1252
    separador: str | None = None       # csv: si no se indica se detecta (; , tab)
    formato_numeros: str = "ar"        # ar (1.234,50) | en (1,234.50)
    planilla_id: str | None = None
    rango: str | None = None
    conexion: str | None = None        # sql: nombre -> DB_URL_<NOMBRE> en el .env
    consulta: str | None = None


@dataclass
class Envio:
    para: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    cco: list[str] = field(default_factory=list)
    asunto: str = "{titulo} - {periodo}"
    cuerpo: str = ("Hola,\n\nTe adjunto el {titulo} de {periodo}.\n\n{resumen}\n\n"
                   "Este informe se generó automáticamente.")


@dataclass
class Programacion:
    frecuencia: str                    # diaria | semanal | mensual
    hora: str = "08:00"
    dia: int = 1                       # mensual: día del mes (1-28)
    dia_semana: str = "lunes"          # semanal

    @property
    def hora_minuto(self) -> tuple[int, int]:
        h, m = self.hora.split(":")
        return int(h), int(m)


@dataclass
class Definicion:
    id: str
    titulo: str
    empresa: str
    fuente: Fuente
    columnas: list[Columna]
    periodo: str
    columna_fecha: str
    indicadores: list[Indicador]
    tablas: list[Tabla] = field(default_factory=list)
    graficos: list[Grafico] = field(default_factory=list)
    filtros: list[Filtro] = field(default_factory=list)
    clave_unica: list[str] = field(default_factory=list)
    resumen_ia: bool = True
    instrucciones_ia: str = ""
    max_palabras: int = 180
    formatos: list[str] = field(default_factory=lambda: ["pdf", "word"])
    envio: Envio | None = None
    programacion: Programacion | None = None
    carpeta_base: Path = Path(".")
    archivo: str = ""                   # ruta del YAML tal como se cargó (para los mensajes de "Arreglo:")

    def columna(self, nombre: str) -> Columna:
        for c in self.columnas:
            if c.nombre == nombre:
                return c
        raise KeyError(nombre)

    def direcciones_de_ejemplo(self) -> list[str]:
        """Un 'Arreglo:' por cada destinatario de un dominio de ejemplo (gerencia@example.com del YAML de muestra)."""
        if self.envio is None:
            return []
        archivo = self.archivo or f"{self.id}.yaml"
        return [f"Arreglo: en {archivo}, envio.{campo}, poné el mail real del cliente en lugar de {e}"
                for campo in ("para", "cc", "cco") for e in getattr(self.envio, campo) if es_de_ejemplo(e)]

    def ruta_fuente(self) -> Path:
        ruta = Path(self.fuente.ruta or "")
        return ruta if ruta.is_absolute() else (self.carpeta_base / ruta)


# --------------------------------------------------------------------------- lectura y validación

class _Lector:
    """Ayuda a leer un dict del YAML acumulando errores con la ruta del campo."""

    def __init__(self) -> None:
        self.errores: list[str] = []

    def error(self, donde: str, mensaje: str) -> None:
        self.errores.append(f"{donde}: {mensaje}")

    def dict(self, valor: Any, donde: str) -> dict:
        if valor is None:
            return {}
        if not isinstance(valor, dict):
            self.error(donde, "tiene que ser un bloque con campos (clave: valor)")
            return {}
        return valor

    def lista(self, valor: Any, donde: str) -> list:
        if valor is None:
            return []
        if not isinstance(valor, list):
            self.error(donde, "tiene que ser una lista (cada elemento empieza con '-')")
            return []
        return valor

    def texto(self, d: dict, clave: str, donde: str, obligatorio: bool = False, defecto: str | None = None):
        valor = d.get(clave, defecto)
        if valor is None or (isinstance(valor, str) and not valor.strip()):
            if obligatorio:
                self.error(f"{donde}.{clave}", "falta")
            return defecto
        if not isinstance(valor, (str, int, float)) or isinstance(valor, bool):
            self.error(f"{donde}.{clave}", "tiene que ser texto")
            return defecto
        return str(valor).strip()

    def opcion(self, d: dict, clave: str, donde: str, opciones: tuple, defecto: str | None = None):
        valor = self.texto(d, clave, donde, obligatorio=defecto is None, defecto=defecto)
        if valor is not None and valor not in opciones:
            self.error(f"{donde}.{clave}", f"valor {valor!r} no válido; opciones: {', '.join(opciones)}")
            return defecto
        return valor

    def entero(self, d: dict, clave: str, donde: str, defecto: int, minimo: int, maximo: int) -> int:
        valor = d.get(clave, defecto)
        if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= maximo:
            self.error(f"{donde}.{clave}", f"tiene que ser un entero entre {minimo} y {maximo}")
            return defecto
        return valor

    def booleano(self, d: dict, clave: str, donde: str, defecto: bool) -> bool:
        valor = d.get(clave, defecto)
        if not isinstance(valor, bool):
            self.error(f"{donde}.{clave}", "tiene que ser true o false")
            return defecto
        return valor

    def ident(self, d: dict, clave: str, donde: str) -> str:
        valor = self.texto(d, clave, donde, obligatorio=True) or ""
        if valor and not _ID.match(valor):
            self.error(f"{donde}.{clave}", f"{valor!r}: usar minúsculas, números y _ (ej.: ventas_totales)")
        return valor

    def emails(self, valor: Any, donde: str) -> list[str]:
        if isinstance(valor, str):
            valor = [v for v in re.split(r"[,;]", valor) if v.strip()]
        salida = []
        for i, e in enumerate(self.lista(valor, donde)):
            e = str(e).strip()
            if not _EMAIL.match(e):
                self.error(f"{donde}[{i}]", f"email inválido: {e!r}")
            else:
                salida.append(e)
        return salida

    def filtros(self, valor: Any, donde: str, columnas: set[str]) -> list[Filtro]:
        salida = []
        for i, f in enumerate(self.lista(valor, donde)):
            lugar = f"{donde}[{i}]"
            f = self.dict(f, lugar)
            col = self.texto(f, "columna", lugar, obligatorio=True)
            op = self.opcion(f, "operador", lugar, OPERADORES, "igual")
            if col and col not in columnas:
                self.error(f"{lugar}.columna", f"{col!r} no está definida en 'columnas'")
            if op in ("en", "no_en") and not isinstance(f.get("valor"), list):
                self.error(f"{lugar}.valor", "con 'en'/'no_en' tiene que ser una lista")
            if op not in ("vacio", "no_vacio") and "valor" not in f:
                self.error(f"{lugar}.valor", "falta")
            salida.append(Filtro(col or "", op or "igual", f.get("valor")))
        return salida


def cargar(ruta: str | Path) -> Definicion:
    ruta = Path(ruta)
    if not ruta.is_file():
        raise ErrorDefinicion(f"No existe el archivo de definición {ruta}")
    try:
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ErrorDefinicion(f"{ruta.name}: el YAML tiene un error de sintaxis: {e}") from e
    except UnicodeDecodeError as e:
        raise ErrorDefinicion(f"{ruta.name}: guardalo como UTF-8") from e
    d = desde_dict(datos, id_por_defecto=ruta.stem.lower().replace("-", "_"), carpeta_base=ruta.parent)
    d.archivo = ruta.as_posix()
    return d


def desde_dict(datos: Any, id_por_defecto: str = "informe", carpeta_base: Path = Path(".")) -> Definicion:
    l = _Lector()
    d = l.dict(datos, "informe")
    if not d:
        raise ErrorDefinicion("La definición está vacía o no es un bloque YAML")

    ident = str(d.get("id") or id_por_defecto)
    if not _ID.match(ident):
        l.error("id", f"{ident!r}: usar minúsculas, números y _")
    titulo = l.texto(d, "titulo", "informe", obligatorio=True) or ""
    empresa = l.texto(d, "empresa", "informe", defecto="") or ""

    # fuente
    f = l.dict(d.get("fuente"), "fuente")
    tipo_fuente = l.opcion(f, "tipo", "fuente", ("csv", "excel", "sheets", "sql"))
    fuente = Fuente(
        tipo=tipo_fuente or "csv",
        ruta=l.texto(f, "ruta", "fuente", obligatorio=tipo_fuente in ("csv", "excel")),
        hoja=l.texto(f, "hoja", "fuente"),
        fila_encabezado=l.entero(f, "fila_encabezado", "fuente", 1, 1, 1000),
        encoding=l.texto(f, "encoding", "fuente"),
        separador=l.texto(f, "separador", "fuente"),
        formato_numeros=l.opcion(f, "formato_numeros", "fuente", ("ar", "en"), "ar") or "ar",
        planilla_id=l.texto(f, "planilla_id", "fuente", obligatorio=tipo_fuente == "sheets"),
        rango=l.texto(f, "rango", "fuente"),
        conexion=l.texto(f, "conexion", "fuente", obligatorio=tipo_fuente == "sql"),
        consulta=l.texto(f, "consulta", "fuente", obligatorio=tipo_fuente == "sql"),
    )
    if fuente.separador is not None and fuente.separador not in (";", ",", "\t", "|", "tab"):
        l.error("fuente.separador", "usar ; , | o tab")
    if fuente.separador == "tab":
        fuente.separador = "\t"
    if fuente.tipo == "sheets" and not (fuente.hoja or fuente.rango):
        l.error("fuente", "para sheets indicar 'hoja' (nombre de la pestaña) o 'rango'")

    # columnas
    columnas: list[Columna] = []
    bloque = l.dict(d.get("columnas"), "columnas")
    if not bloque:
        l.error("columnas", "falta (qué columnas usar y de qué tipo)")
    for nombre, cfg in bloque.items():
        lugar = f"columnas.{nombre}"
        if not isinstance(nombre, str) or not _ID.match(nombre):
            l.error(lugar, "el nombre interno tiene que ser minúsculas, números y _")
            continue
        if isinstance(cfg, str):  # forma corta:  total: Total
            cfg = {"origen": cfg}
        cfg = l.dict(cfg, lugar)
        columnas.append(Columna(
            nombre=nombre,
            origen=l.texto(cfg, "origen", lugar, defecto=nombre) or nombre,
            tipo=l.opcion(cfg, "tipo", lugar, TIPOS_COLUMNA, "texto") or "texto",
            obligatoria=l.booleano(cfg, "obligatoria", lugar, False),
        ))
    nombres = {c.nombre for c in columnas}
    origenes = [normalizar_encabezado(c.origen) for c in columnas]
    for o in {o for o in origenes if origenes.count(o) > 1}:
        l.error("columnas", f"dos columnas leen el mismo encabezado {o!r}")

    # período
    p = l.dict(d.get("periodo"), "periodo")
    tipo_periodo = l.opcion(p, "tipo", "periodo", TIPOS, "mes") or "mes"
    columna_fecha = l.texto(p, "columna_fecha", "periodo", defecto="fecha") or "fecha"
    if columna_fecha not in nombres:
        l.error("periodo.columna_fecha", f"{columna_fecha!r} no está en 'columnas'")
    elif next(c for c in columnas if c.nombre == columna_fecha).tipo != "fecha":
        l.error("periodo.columna_fecha", f"la columna {columna_fecha!r} tiene que ser de tipo fecha")
    else:
        next(c for c in columnas if c.nombre == columna_fecha).obligatoria = True

    numericas = {c.nombre for c in columnas if c.tipo in ("monto", "numero")}

    def chequear_operacion(lugar: str, operacion: str | None, columna: str | None) -> None:
        if operacion in ("suma", "promedio", "maximo", "minimo"):
            if not columna:
                l.error(lugar, f"la operación {operacion!r} necesita 'columna'")
            elif columna not in numericas:
                l.error(lugar, f"{columna!r} tiene que ser una columna de tipo monto o numero")
        elif operacion == "contar_distintos" and columna not in nombres:
            l.error(lugar, "contar_distintos necesita una 'columna' definida")
        elif columna and columna not in nombres:
            l.error(lugar, f"{columna!r} no está en 'columnas'")

    # indicadores
    indicadores: list[Indicador] = []
    for i, cfg in enumerate(l.lista(d.get("indicadores"), "indicadores")):
        lugar = f"indicadores[{i}]"
        cfg = l.dict(cfg, lugar)
        operacion = l.opcion(cfg, "operacion", lugar, OPERACIONES + ("division",), "suma")
        ind = Indicador(
            id=l.ident(cfg, "id", lugar),
            titulo=l.texto(cfg, "titulo", lugar, obligatorio=True) or "",
            operacion=operacion or "suma",
            columna=l.texto(cfg, "columna", lugar),
            formato=l.opcion(cfg, "formato", lugar, FORMATOS, "numero") or "numero",
            comparar=l.booleano(cfg, "comparar", lugar, True),
            filtros=l.filtros(cfg.get("filtros"), f"{lugar}.filtros", nombres),
            numerador=l.texto(cfg, "numerador", lugar),
            denominador=l.texto(cfg, "denominador", lugar),
            por_cien=l.booleano(cfg, "por_cien", lugar, False),
        )
        if ind.operacion == "division":
            previos = {x.id for x in indicadores}
            for parte in ("numerador", "denominador"):
                ref = getattr(ind, parte)
                if not ref or ref not in previos:
                    l.error(f"{lugar}.{parte}", "tiene que ser el id de un indicador definido más arriba")
        else:
            chequear_operacion(lugar, ind.operacion, ind.columna)
        indicadores.append(ind)
    if not indicadores:
        l.error("indicadores", "definí al menos un indicador")
    ids = [x.id for x in indicadores]
    for repetido in {x for x in ids if ids.count(x) > 1}:
        l.error("indicadores", f"id repetido: {repetido!r}")

    # tablas
    tablas: list[Tabla] = []
    for i, cfg in enumerate(l.lista(d.get("tablas"), "tablas")):
        lugar = f"tablas[{i}]"
        cfg = l.dict(cfg, lugar)
        t = Tabla(
            id=l.ident(cfg, "id", lugar),
            titulo=l.texto(cfg, "titulo", lugar, obligatorio=True) or "",
            tipo=l.opcion(cfg, "tipo", lugar, ("ranking", "serie"), "ranking") or "ranking",
            agrupar_por=l.texto(cfg, "agrupar_por", lugar),
            agrupar_fecha=l.opcion(cfg, "agrupar_fecha", lugar, ("dia", "semana", "mes"), "dia") or "dia",
            operacion=l.opcion(cfg, "operacion", lugar, OPERACIONES, "suma") or "suma",
            columna=l.texto(cfg, "columna", lugar),
            formato=l.opcion(cfg, "formato", lugar, FORMATOS, "numero") or "numero",
            limite=l.entero(cfg, "limite", lugar, 10, 1, 100),
            orden=l.opcion(cfg, "orden", lugar, ("desc", "asc"), "desc") or "desc",
            comparar=l.booleano(cfg, "comparar", lugar, True),
            filtros=l.filtros(cfg.get("filtros"), f"{lugar}.filtros", nombres),
        )
        if t.tipo == "ranking" and (not t.agrupar_por or t.agrupar_por not in nombres):
            l.error(f"{lugar}.agrupar_por", "un ranking necesita 'agrupar_por' con una columna definida")
        chequear_operacion(lugar, t.operacion, t.columna)
        tablas.append(t)
    ids_tablas = [t.id for t in tablas]
    for repetido in {x for x in ids_tablas if ids_tablas.count(x) > 1}:
        l.error("tablas", f"id repetido: {repetido!r}")

    graficos = []
    for i, cfg in enumerate(l.lista(d.get("graficos"), "graficos")):
        lugar = f"graficos[{i}]"
        cfg = l.dict(cfg, lugar)
        g = Grafico(tabla=l.texto(cfg, "tabla", lugar, obligatorio=True) or "",
                    tipo=l.opcion(cfg, "tipo", lugar, ("barras", "barras_h", "linea"), "barras") or "barras",
                    titulo=l.texto(cfg, "titulo", lugar))
        if g.tabla and g.tabla not in ids_tablas:
            l.error(f"{lugar}.tabla", f"{g.tabla!r} no es el id de una tabla")
        graficos.append(g)

    filtros = l.filtros(d.get("filtros"), "filtros", nombres)
    clave_unica = [str(c) for c in l.lista(d.get("clave_unica"), "clave_unica")]
    for c in clave_unica:
        if c not in nombres:
            l.error("clave_unica", f"{c!r} no está en 'columnas'")

    r = l.dict(d.get("resumen_ia"), "resumen_ia")
    s = l.dict(d.get("salida"), "salida")
    formatos = [str(x).lower() for x in l.lista(s.get("formatos", ["pdf", "word"]), "salida.formatos")]
    for x in formatos:
        if x not in ("pdf", "word"):
            l.error("salida.formatos", f"{x!r}: usar pdf y/o word")
    if not formatos:
        l.error("salida.formatos", "indicar al menos pdf o word")

    envio = None
    if d.get("envio") is not None:
        e = l.dict(d.get("envio"), "envio")
        envio = Envio(para=l.emails(e.get("para"), "envio.para"), cc=l.emails(e.get("cc"), "envio.cc"),
                      cco=l.emails(e.get("cco"), "envio.cco"),
                      asunto=l.texto(e, "asunto", "envio", defecto=Envio.asunto) or Envio.asunto,
                      cuerpo=l.texto(e, "cuerpo", "envio", defecto=Envio.cuerpo) or Envio.cuerpo)
        if not envio.para:
            l.error("envio.para", "indicar al menos un destinatario")
        if re.search(r"[\r\n]", envio.asunto):
            l.error("envio.asunto", "no puede tener saltos de línea")
        for plantilla, nombre in ((envio.asunto, "asunto"), (envio.cuerpo, "cuerpo")):
            # se valida con el mismo parser que usa format_map al enviar: una llave suelta ("{" o "}") fallaría
            # recién en el momento del envío; para escribir una llave literal se duplica: {{ }}
            try:
                campos = [(c, conv, spec) for _, c, spec, conv in string.Formatter().parse(plantilla) if c is not None]
            except ValueError:
                l.error(f"envio.{nombre}", "tiene una llave { o } suelta (para escribirla como texto: {{ o }})")
                continue
            for campo, conversion, especificacion in campos:
                if campo not in ("titulo", "periodo", "empresa", "resumen") or conversion or especificacion:
                    l.error(f"envio.{nombre}", f"campo {{{campo}}} desconocido; usar titulo, periodo, empresa, resumen")

    programacion = None
    if d.get("programacion") is not None:
        pr = l.dict(d.get("programacion"), "programacion")
        programacion = Programacion(
            frecuencia=l.opcion(pr, "frecuencia", "programacion", ("diaria", "semanal", "mensual")) or "mensual",
            hora=l.texto(pr, "hora", "programacion", defecto="08:00") or "08:00",
            dia=l.entero(pr, "dia", "programacion", 1, 1, 28),
            dia_semana=(l.opcion(pr, "dia_semana", "programacion", DIAS_SEMANA, "lunes") or "lunes"),
        )
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", programacion.hora):
            l.error("programacion.hora", "formato HH:MM de 24 horas (ej.: 08:30)")
        esperado = {"diaria": "dia", "semanal": "semana", "mensual": "mes"}[programacion.frecuencia]
        if tipo_periodo not in (esperado, "trimestre", "anio") and programacion.frecuencia != "diaria":
            l.error("programacion.frecuencia", f"no combina con periodo.tipo {tipo_periodo!r}")

    if l.errores:
        raise ErrorDefinicion("La definición del informe tiene errores:\n- " + "\n- ".join(l.errores))
    return Definicion(
        id=ident, titulo=titulo, empresa=empresa, fuente=fuente, columnas=columnas, periodo=tipo_periodo,
        columna_fecha=columna_fecha, indicadores=indicadores, tablas=tablas, graficos=graficos, filtros=filtros,
        clave_unica=clave_unica, resumen_ia=l.booleano(r, "activo", "resumen_ia", True),
        instrucciones_ia=l.texto(r, "instrucciones", "resumen_ia", defecto="") or "",
        max_palabras=l.entero(r, "max_palabras", "resumen_ia", 180, 40, 600), formatos=formatos, envio=envio,
        programacion=programacion, carpeta_base=carpeta_base,
    )
