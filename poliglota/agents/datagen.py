"""Generación de valores sintéticos coherentes con el tipo, el nombre y las restricciones."""
from __future__ import annotations

import json
import math
import os
import random
import re
import string
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from ..models import Column, Table

INT_LIMITS = {"tinyint": 127, "smallint": 32767, "mediumint": 8388607, "int": 2147483647,
              "bigint": 9223372036854775807, "year": 2155}
INT_TYPES = set(INT_LIMITS) - {"year"}
DECIMAL_TYPES = {"decimal", "numeric", "money"}
FLOAT_TYPES = {"float", "double", "real"}
DATETIME_TYPES = {"datetime", "timestamp", "timestamptz"}
TEXT_TYPES = {"varchar", "char", "text", "tinytext", "mediumtext", "longtext", "citext", "name"}
BINARY_TYPES = {"bytea", "blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary"}

PERSON_TABLES = ("cliente", "usuario", "persona", "empleado", "estudiante", "alumno", "profesor",
                 "docente", "autor", "paciente", "medico", "doctor", "socio", "miembro", "contacto",
                 "vendedor", "conductor", "huesped", "lector", "afiliado", "propietario", "tecnico",
                 "instructor", "director", "customer", "user", "employee", "student", "person", "author")

FIRST = ["Ana", "Luis", "Carlos", "María", "Juliana", "Andrés", "Camila", "Santiago", "Valentina", "Mateo",
         "Daniela", "Sebastián", "Laura", "Felipe", "Sofía", "Jorge", "Paula", "Diego", "Natalia", "Tomás"]
LAST = ["García", "Rodríguez", "Martínez", "López", "Gómez", "Pérez", "Sánchez", "Ramírez", "Torres",
        "Restrepo", "Vargas", "Castro", "Ortiz", "Rojas", "Moreno", "Jiménez", "Muñoz", "Álvarez"]
CITIES = ["Medellín", "Bogotá", "Cali", "Barranquilla", "Cartagena", "Bucaramanga", "Pereira", "Manizales",
          "Envigado", "Itagüí", "Santa Marta", "Cúcuta", "Ibagué", "Pasto", "Montería"]
COUNTRIES = ["Colombia", "México", "Argentina", "Chile", "Perú", "Ecuador", "España", "Uruguay"]
PRODUCTS = ["Teclado", "Mouse", "Monitor", "Portátil", "Audífonos", "Cámara", "Parlante", "Tablet",
            "Impresora", "Router", "Silla", "Escritorio", "Lámpara", "Mochila", "Cuaderno", "Celular"]
ADJECTIVES = ["Pro", "Max", "Lite", "Plus", "Básico", "Premium", "Eco", "Ultra", "Mini", "Smart"]
CATEGORIES = ["Tecnología", "Hogar", "Deportes", "Oficina", "Juguetes", "Ropa", "Libros", "Salud",
              "Belleza", "Mascotas", "Música", "Jardín"]
COURSES = ["Bases de Datos", "Cálculo", "Programación", "Física", "Estadística", "Redes", "Álgebra",
           "Ingeniería de Software", "Sistemas Operativos", "Inteligencia Artificial", "Ética", "Inglés"]
AREAS = ["Ingeniería", "Ciencias", "Humanidades", "Salud", "Economía", "Artes", "Derecho", "Educación"]
PROGRAMS = ["Ingeniería Informática", "Tecnología en Sistemas", "Ingeniería Civil", "Administración",
            "Contaduría", "Diseño Gráfico", "Biología", "Psicología"]
COMPANIES = ["Andina", "Sol", "Pacífico", "Montaña", "Río", "Cóndor", "Orquídea", "Café", "Valle"]
WORDS = ["proyecto", "servicio", "registro", "elemento", "recurso", "evento", "documento", "tarea",
         "actividad", "producto", "sesión", "reporte"]
STATES = ["activo", "inactivo", "pendiente", "aprobado", "cancelado"]
COLORS = ["rojo", "azul", "verde", "negro", "blanco", "gris", "amarillo"]
JOBS = ["Analista", "Desarrollador", "Gerente", "Asistente", "Coordinador", "Auxiliar", "Ingeniero"]


def _slug(text: str) -> str:
    table = str.maketrans("áéíóúñÁÉÍÓÚÑü", "aeiounAEIOUNu")
    return re.sub(r"[^a-z0-9]", "", text.translate(table).lower())


# --------------------------------------------------------------- reglas CHECK
@dataclass
class ColumnRule:
    min: Any = None
    max: Any = None
    min_excl: bool = False
    max_excl: bool = False
    choices: list[Any] | None = None
    not_equal: list[Any] = field(default_factory=list)
    minlen: int | None = None
    maxlen: int | None = None
    like: str | None = None


@dataclass
class CrossRule:
    left: str
    op: str
    right: str


_CAST = re.compile(r"::\s*[A-Za-z_]+(?:\s+(?:varying|precision|without\s+time\s+zone|with\s+time\s+zone))?"
                   r"(?:\s*\[\])?", re.I)


def _literal(tok: str) -> Any:
    tok = tok.strip()
    if tok.startswith("'") and tok.endswith("'"):
        return tok[1:-1].replace("''", "'")
    try:
        return int(tok)
    except ValueError:
        try:
            return float(tok)
        except ValueError:
            return tok


def _date_or_num(tok: str) -> Any:
    tok = tok.strip().strip("'")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", tok):
        return date.fromisoformat(tok)
    return _literal(tok)


def parse_checks(table: Table) -> tuple[dict[str, ColumnRule], list[CrossRule]]:
    rules: dict[str, ColumnRule] = {}
    cross: list[CrossRule] = []
    cols = {c.name.lower(): c.name for c in table.columns}

    def rule(name: str) -> ColumnRule | None:
        real = cols.get(name.lower())
        if real is None:
            return None
        return rules.setdefault(real, ColumnRule())

    for ck in table.checks:
        text = re.sub(r"_\w+(?=')", "", ck.clause)        # introductores _utf8mb4'x' de MySQL
        text = _CAST.sub("", text).replace("`", "").replace('"', "")
        text = re.sub(r"\\'", "''", text)
        for m in re.finditer(r"(\w+)\s+IN\s*\(([^()]*)\)", text, re.I):
            r = rule(m.group(1))
            if r is not None:
                r.choices = [_literal(t) for t in re.findall(r"'(?:[^']|'')*'|-?\d+(?:\.\d+)?", m.group(2))]
        for m in re.finditer(r"(\w+)\s*=\s*ANY\s*\(+\s*ARRAY\s*\[(.*?)\]", text, re.I):
            r = rule(m.group(1))
            if r is not None:
                r.choices = [_literal(t) for t in re.findall(r"'(?:[^']|'')*'|-?\d+(?:\.\d+)?", m.group(2))]
        eqs: dict[str, list] = {}
        for m in re.finditer(r"(\w+)\s*=\s*('(?:[^']|'')*')", text):
            eqs.setdefault(m.group(1), []).append(_literal(m.group(2)))
        for name, values in eqs.items():
            r = rule(name)
            if r is not None and r.choices is None:
                r.choices = values
        for m in re.finditer(r"(?:char_length|character_length|length)\s*\(+\s*(\w+)\s*\)+\s*(>=|>|<=|<|=)\s*(\d+)",
                             text, re.I):
            r = rule(m.group(1))
            if r is None:
                continue
            n, op = int(m.group(3)), m.group(2)
            if op in (">=", ">", "="):
                r.minlen = n + (1 if op == ">" else 0)
            if op in ("<=", "<", "="):
                r.maxlen = n - (1 if op == "<" else 0)
        for m in re.finditer(r"(\w+)\s+LIKE\s+'([^']*)'", text, re.I):
            r = rule(m.group(1))
            if r is not None:
                r.like = m.group(2)
        for m in re.finditer(r"(\w+)\s*(<>|!=)\s*('(?:[^']|'')*'|-?\d+(?:\.\d+)?)", text):
            r = rule(m.group(1))
            if r is not None:
                val = _literal(m.group(3))
                r.not_equal.append(val)
                if val == "":
                    r.minlen = max(r.minlen or 0, 1)

        flat = re.sub(r"[()]", " ", text)
        for m in re.finditer(r"(\w+)\s+BETWEEN\s+('?[\d.\-]+'?)\s+AND\s+('?[\d.\-]+'?)", flat, re.I):
            r = rule(m.group(1))
            if r is not None:
                r.min, r.max = _date_or_num(m.group(2)), _date_or_num(m.group(3))
        num = r"(-?\d+(?:\.\d+)?|'\d{4}-\d{2}-\d{2}[^']*')"
        for m in re.finditer(r"(\w+)\s*(>=|<=|>|<)\s*" + num, flat):
            _bound(rule(m.group(1)), m.group(2), _date_or_num(m.group(3)[:11] if "'" in m.group(3) else m.group(3)))
        for m in re.finditer(num + r"\s*(>=|<=|>|<)\s*(\w+)\b", flat):
            flip = {">=": "<=", "<=": ">=", ">": "<", "<": ">"}[m.group(2)]
            _bound(rule(m.group(3)), flip, _date_or_num(m.group(1)[:11] if "'" in m.group(1) else m.group(1)))
        for m in re.finditer(r"(\w+)\s*(>=|<=|>|<|<>|!=)\s*(\w+)", flat):
            left, right = cols.get(m.group(1).lower()), cols.get(m.group(3).lower())
            if left and right and left != right:
                cross.append(CrossRule(left, m.group(2), right))
    return rules, cross


def _bound(r: ColumnRule | None, op: str, value: Any) -> None:
    if r is None or isinstance(value, str):
        return
    if op in (">", ">="):
        if r.min is None or value >= r.min:
            r.min, r.min_excl = value, op == ">"
    else:
        if r.max is None or value <= r.max:
            r.max, r.max_excl = value, op == "<"


# ------------------------------------------------------------------- fábrica
class ValueFactory:
    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.fake = None
        try:
            from faker import Faker

            self.fake = Faker("es_CO")
            self.fake.seed_instance(seed if seed is not None else self.rng.randint(0, 10**6))
        except Exception:  # noqa: BLE001 - Faker es opcional
            self.fake = None

    # ---------------------------------------------------------------- API
    def value(self, table: Table, col: Column, idx: int, rule: ColumnRule | None = None,
              unique: bool = False, attempt: int = 0, shrink: int = 0) -> Any:
        rule = rule or ColumnRule()
        t = col.data_type
        conservative = attempt >= 4
        if rule.choices:
            options = [c for c in rule.choices if c not in rule.not_equal] or rule.choices
            v = options[idx % len(options)] if unique else self.rng.choice(options)
            return self._coerce(v, col)
        if col.enum_values:
            return col.enum_values[idx % len(col.enum_values)] if unique else self.rng.choice(col.enum_values)
        if col.is_boolean:
            return self.rng.random() < 0.7
        if t in INT_TYPES:
            return self._int(table, col, idx, rule, unique, attempt, conservative)
        if t == "year":
            return self._int(table, col, idx, rule, unique, attempt, conservative, year=True)
        if t in DECIMAL_TYPES or t in FLOAT_TYPES:
            return self._number(col, idx, rule, unique, attempt, conservative)
        if t == "date":
            return self._date(col, idx, rule, unique)
        if t in DATETIME_TYPES:
            d = self._date(col, idx, rule, unique)
            return datetime(d.year, d.month, d.day, self.rng.randint(7, 20), self.rng.randint(0, 59),
                            self.rng.randint(0, 59))
        if t == "time":
            return time(self.rng.randint(6, 21), self.rng.choice([0, 15, 30, 45]))
        if t in ("json", "jsonb"):
            return json.dumps({"origen": "sintetico", "indice": idx + 1,
                               "etiqueta": self.rng.choice(WORDS)}, ensure_ascii=False)
        if t == "uuid":
            return str(uuid.UUID(int=self.rng.getrandbits(128), version=4))
        if t in BINARY_TYPES:
            size = min(col.max_length or 16, 16)
            return os.urandom(max(1, size))
        if t == "array":
            base = col.array_of or "text"
            if base in INT_TYPES:
                return [self.rng.randint(1, 100) for _ in range(3)]
            return [self.rng.choice(WORDS) for _ in range(3)]
        if t == "inet":
            return f"192.168.{self.rng.randint(0, 254)}.{self.rng.randint(1, 254)}"
        if t == "interval":
            return f"{self.rng.randint(1, 30)} days"
        if t == "bit":
            return 1
        if t == "xml":
            return f"<dato>{idx + 1}</dato>"
        if t in ("point", "geometry", "polygon", "linestring", "tsvector"):
            return None
        return self._text(table, col, idx, rule, unique, attempt, shrink)

    # ------------------------------------------------------------ numéricos
    def _int(self, table, col, idx, rule, unique, attempt, conservative, year=False):
        name = col.name.lower()
        type_max = INT_LIMITS.get(col.data_type, 2147483647)
        type_min = 0 if col.unsigned else -type_max - 1
        if col.unsigned and col.data_type != "year":
            type_max = type_max * 2 + 1
        if year:
            type_min, type_max = 1901, 2155
        lo, hi = 1, min(1000, type_max)
        semantic = [(("edad", "age"), (18, 80)), (("cantidad", "stock", "unidades", "existencia", "qty",
                                                     "quantity", "cupo", "capacidad"), (1, 100)),
                    (("anio", "año", "year", "ano_"), (1990, 2025)), (("semestre", "nivel"), (1, 10)),
                    (("credito",), (1, 6)), (("nota", "calificacion", "puntaje", "estrellas", "rating"), (1, 5)),
                    (("piso", "numero_hab", "habitacion"), (1, 30)), (("duracion", "minutos", "horas"), (1, 180)),
                    (("documento", "cedula", "dni", "identificacion"), (10_000_000, 1_999_999_999)),
                    (("telefono", "celular", "movil"), (3_000_000_000, 3_299_999_999)),
                    (("precio", "valor", "costo", "monto", "total", "salario", "sueldo"), (1000, 500000))]
        for keys, (a, b) in semantic:
            if any(k in name for k in keys):
                lo, hi = a, b
                break
        if year:
            lo, hi = 1990, 2025
        if rule.min is not None and not isinstance(rule.min, date):
            lo = max(lo, math.floor(rule.min) + 1 if rule.min_excl else math.ceil(rule.min))
            if rule.max is None and hi < lo:
                hi = lo + 1000
        if rule.max is not None and not isinstance(rule.max, date):
            hi = min(hi, math.ceil(rule.max) - 1 if rule.max_excl else math.floor(rule.max))
        if rule.min is not None and rule.max is not None and lo > hi:
            lo = math.ceil(rule.min) + (1 if rule.min_excl else 0)
            hi = math.floor(rule.max) - (1 if rule.max_excl else 0)
        lo, hi = max(lo, type_min), min(hi, type_max)
        if lo > hi:
            lo, hi = max(type_min, 0), min(type_max, 100)
        if conservative and not unique:
            hi = min(hi, lo + 10)
        if unique:
            span = hi - lo + 1
            if span < 1000 and (rule.min is None and rule.max is None) and not year:
                hi = min(type_max, lo + 1_000_000)
                span = hi - lo + 1
            base = lo + idx + attempt * 7919
            value = lo + (base - lo) % span if span > 0 else lo
        else:
            value = self.rng.randint(lo, hi)
        tries = 0
        while value in rule.not_equal and tries < 20:
            value = self.rng.randint(lo, hi)
            tries += 1
        return value

    def _number(self, col, idx, rule, unique, attempt, conservative):
        name = col.name.lower()
        prec = col.precision or 10
        scale = col.scale if col.scale is not None else (2 if col.data_type in DECIMAL_TYPES else 2)
        if col.data_type in FLOAT_TYPES:
            type_max = 1e9
        else:
            type_max = float(10 ** max(prec - scale, 0)) - 10 ** (-scale) if prec else 1e9
        lo, hi = 1.0, 1000.0
        for keys, (a, b) in [(("precio", "valor", "costo", "monto", "total", "salario", "sueldo", "subtotal",
                               "pago", "tarifa", "saldo", "presupuesto"), (1000.0, 2_000_000.0)),
                             (("nota", "calificacion", "promedio"), (0.0, 5.0)),
                             (("porcentaje", "descuento", "iva", "tasa", "impuesto"), (0.0, 30.0)),
                             (("peso", "altura", "estatura"), (1.0, 200.0)),
                             (("latitud",), (-4.0, 12.0)), (("longitud",), (-79.0, -67.0))]:
            if any(k in name for k in keys):
                lo, hi = a, b
                break
        if rule.min is not None and not isinstance(rule.min, date):
            lo = max(lo, float(rule.min) + (10 ** -scale if rule.min_excl else 0))
            if hi < lo:
                hi = lo + 1000
        if rule.max is not None and not isinstance(rule.max, date):
            hi = min(hi, float(rule.max) - (10 ** -scale if rule.max_excl else 0))
        hi = min(hi, type_max)
        if lo > hi:
            lo = max(0.0, min(hi, 1.0))
        if conservative:
            hi = min(hi, lo + 10)
        value = self.rng.uniform(lo, hi)
        if unique:
            value = lo + ((idx + 1) * 1.37 + attempt) % max(hi - lo, 1)
        if col.data_type in FLOAT_TYPES:
            return round(value, 2)
        quant = Decimal(1).scaleb(-scale) if scale else Decimal(1)
        dec = Decimal(str(value)).quantize(quant, rounding=ROUND_DOWN)
        if rule.min is not None and rule.min_excl and dec <= Decimal(str(rule.min)):
            dec = Decimal(str(rule.min)) + quant
        return dec

    # --------------------------------------------------------------- fechas
    def _date(self, col, idx, rule, unique):
        name = col.name.lower()
        start, end = date(2020, 1, 1), date(2025, 12, 31)
        if any(k in name for k in ("nacimiento", "birth", "nac")):
            start, end = date(1960, 1, 1), date(2005, 12, 31)
        elif any(k in name for k in ("fin", "salida", "entrega", "vence", "devolucion", "end")):
            start, end = date(2024, 1, 1), date(2025, 12, 31)
        elif any(k in name for k in ("inicio", "ingreso", "registro", "creacion", "alta", "start")):
            start, end = date(2020, 1, 1), date(2023, 12, 31)
        if isinstance(rule.min, date):
            start = max(start, rule.min + timedelta(days=1 if rule.min_excl else 0))
        if isinstance(rule.max, date):
            end = min(end, rule.max - timedelta(days=1 if rule.max_excl else 0))
        if start > end:
            start, end = (rule.min or start), (rule.min or start) + timedelta(days=365)
        span = (end - start).days
        offset = (idx * 3) % (span + 1) if unique else self.rng.randint(0, max(span, 0))
        return start + timedelta(days=offset)

    # ---------------------------------------------------------------- texto
    def _text(self, table, col, idx, rule, unique, attempt, shrink):
        maxlen = col.max_length or (1 if col.data_type == "char" else 255)
        if rule.maxlen:
            maxlen = min(maxlen, rule.maxlen)
        if shrink:
            maxlen = max(1, maxlen // (2 ** shrink))
        if col.data_type == "char" and maxlen <= 3:
            letters = string.ascii_uppercase
            if unique:
                out, n = "", idx + attempt * 31
                for _ in range(maxlen):
                    out = letters[n % 26] + out
                    n //= 26
                return out
            return "".join(self.rng.choice(letters) for _ in range(maxlen))

        if rule.like:
            value = self._like(rule.like, idx)
        else:
            value = self._semantic(table, col, idx)
        name = col.name.lower()
        already_unique = any(k in name for k in ("email", "correo", "codigo", "sku", "usuario", "username",
                                                   "login", "documento", "cedula", "isbn", "dni", "nit"))
        if unique and (not already_unique or attempt):
            suffix = f"-{idx + 1}" if attempt == 0 else f"-{idx + 1}{self.rng.randint(100, 999)}"
            if "@" in value and not rule.like:
                user, dom = value.split("@", 1)
                value = f"{user}{suffix.replace('-', '.')}@{dom}"
            elif len(suffix) < maxlen:
                value = value[: maxlen - len(suffix)] + suffix
            else:
                value = self._base36(idx + attempt * 977, maxlen)
        if rule.minlen and len(value) < rule.minlen:
            value = value + "x" * (rule.minlen - len(value))
        if len(value) > maxlen:
            if "@" in value and maxlen >= 8:
                user, dom = value.split("@", 1)
                dom = "x.co"
                value = user[: maxlen - len(dom) - 1] + "@" + dom
            else:
                value = value[:maxlen]
        while value in rule.not_equal:
            value = (value + self.rng.choice(string.ascii_lowercase))[:maxlen]
        return value

    @staticmethod
    def _base36(n: int, width: int) -> str:
        chars = string.digits + string.ascii_uppercase
        out = ""
        while n or not out:
            out = chars[n % 36] + out
            n //= 36
        return out.rjust(min(width, max(len(out), 1)), "0")[-width:]

    def _like(self, pattern: str, idx: int) -> str:
        out = []
        for ch in pattern:
            if ch == "%":
                out.append(f"{self.rng.choice(WORDS)}{idx + 1}")
            elif ch == "_":
                out.append(self.rng.choice(string.ascii_lowercase))
            else:
                out.append(ch)
        return "".join(out)

    def _first(self) -> str:
        return self.fake.first_name() if self.fake else self.rng.choice(FIRST)

    def _last(self) -> str:
        return self.fake.last_name() if self.fake else self.rng.choice(LAST)

    def _sentence(self) -> str:
        if self.fake:
            return self.fake.sentence(nb_words=8)
        return f"{self.rng.choice(WORDS).capitalize()} {self.rng.choice(ADJECTIVES).lower()} de prueba " \
               f"generado para {self.rng.choice(CITIES)}."

    def _semantic(self, table: Table, col: Column, idx: int) -> str:
        n = col.name.lower()
        tname = table.name.lower()
        r = self.rng
        has = lambda *keys: any(k in n for k in keys)  # noqa: E731
        if has("email", "correo", "mail"):
            return f"{_slug(self._first())}.{_slug(self._last())}{idx + 1}@{r.choice(['correo.com', 'mail.co', 'ejemplo.org'])}"
        if has("telefono", "celular", "movil", "phone", "tel"):
            return "3" + "".join(str(r.randint(0, 9)) for _ in range(9))
        if has("apellido", "last_name", "surname"):
            return self._last()
        if n in ("nombre", "nombres", "name", "first_name", "primer_nombre", "nombre_completo", "full_name") \
                or n.startswith("nombre"):
            if any(p in tname for p in PERSON_TABLES):
                full = n in ("nombre_completo", "full_name")
                return f"{self._first()} {self._last()}" if full else self._first()
            if any(p in tname for p in ("producto", "articulo", "item", "product")):
                return f"{r.choice(PRODUCTS)} {r.choice(ADJECTIVES)}"
            if any(p in tname for p in ("categoria", "tipo", "clase", "category")):
                return r.choice(CATEGORIES)
            if any(p in tname for p in ("curso", "materia", "asignatura", "course")):
                return r.choice(COURSES)
            if any(p in tname for p in ("ciudad", "municipio", "city")):
                return r.choice(CITIES)
            if "pais" in tname:
                return r.choice(COUNTRIES)
            if any(p in tname for p in ("facultad", "departamento", "area", "dependencia")):
                return f"{'Facultad de ' if 'facultad' in tname else ''}{r.choice(AREAS)}"
            if any(p in tname for p in ("programa", "carrera")):
                return r.choice(PROGRAMS)
            if any(p in tname for p in ("empresa", "proveedor", "compania", "editorial", "marca", "tienda",
                                        "sede", "sucursal", "banco", "aerolinea")):
                return self.fake.company() if self.fake else f"{r.choice(COMPANIES)} S.A.S."
            return f"{tname.replace('_', ' ').title()} {r.choice(ADJECTIVES)}"
        if has("direccion", "address", "domicilio"):
            return self.fake.street_address() if self.fake else f"Calle {r.randint(1, 120)} # {r.randint(1, 99)}-{r.randint(1, 99)}"
        if has("ciudad", "city", "municipio"):
            return r.choice(CITIES)
        if has("pais", "country"):
            return r.choice(COUNTRIES)
        if has("descripcion", "detalle", "observacion", "comentario", "resena", "contenido", "mensaje",
               "biografia", "resumen", "description", "notas", "motivo"):
            return self._sentence()
        if has("titulo", "title", "asunto"):
            return f"{r.choice(WORDS).capitalize()} {r.choice(ADJECTIVES)} {idx + 1}"
        if has("codigo", "sku", "referencia", "serial", "placa", "code"):
            return f"{_slug(tname)[:3].upper()}-{idx + 1:05d}"
        if has("documento", "cedula", "dni", "identificacion", "nit", "pasaporte"):
            return str(10_000_000 + idx * 7919 + r.randint(0, 7000))
        if has("url", "web", "sitio", "pagina", "enlace", "link"):
            return f"https://www.{_slug(tname)}{idx + 1}.com"
        if has("genero", "sexo", "gender"):
            return r.choice(["M", "F"]) if (col.max_length or 10) < 9 else r.choice(["Masculino", "Femenino"])
        if has("estado", "status", "situacion"):
            return r.choice(STATES)
        if has("isbn"):
            return "978" + "".join(str(r.randint(0, 9)) for _ in range(10))
        if has("password", "clave", "contrasena", "hash"):
            return uuid.uuid4().hex
        if has("usuario", "username", "login", "nick"):
            return f"user{idx + 1}"
        if has("color"):
            return r.choice(COLORS)
        if has("cargo", "puesto", "rol", "ocupacion"):
            return r.choice(JOBS)
        if has("especialidad", "profesion"):
            return r.choice(AREAS)
        if has("moneda", "currency"):
            return "COP"
        if has("idioma", "lenguaje"):
            return r.choice(["Español", "Inglés", "Portugués"])
        if has("barrio"):
            return f"Barrio {r.choice(LAST)}"
        if has("marca", "brand"):
            return r.choice(COMPANIES)
        if has("tipo", "categoria", "clase"):
            return r.choice(CATEGORIES)
        if col.data_type == "text":
            return self._sentence()
        return f"{r.choice(WORDS)} {idx + 1}"

    def _coerce(self, value: Any, col: Column) -> Any:
        t = col.data_type
        try:
            if t in INT_TYPES or t == "year":
                return int(value)
            if t in DECIMAL_TYPES:
                return Decimal(str(value))
            if t in FLOAT_TYPES:
                return float(value)
            if col.is_boolean and isinstance(value, str):
                return value.lower() in ("1", "true", "t", "si", "sí")
        except (TypeError, ValueError, ArithmeticError):
            return value
        return value if not isinstance(value, (int, float)) or t not in TEXT_TYPES else str(value)
