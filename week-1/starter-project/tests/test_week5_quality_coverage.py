"""Cobertura de calidad (Semana 5, skill `qa-test-auditor`): casos borde reales sobre
`src/domain/sla_calculator.py`, `src/domain/triage_rules.py` y `src/application/services.py`.

Objetivo explícito: estos tres módulos tienen reglas de negocio con ramas que hoy NO están
cubiertas por `uv run pytest` (solo por los auto-chequeos de `python -m src.domain.<módulo>`,
que no corren en la suite), o cuyo único cubrimiento pasa por un escenario HTTP/CLI que no
aísla la rama exacta. Cada prueba aquí referencia la línea/rama de negocio que verifica, y se
diseñó para fallar si esa rama se invierte (señal (d) de `qa-test-auditor`): `uv run pytest
tests/test_week5_quality_coverage.py -v` debe fallar si alguien cambia, por ejemplo, `<` por
`<=` en el umbral de escalamiento, o invierte `status != "RESOLVED"`.

100% offline, sin red ni `GEMINI_API_KEY`: `src/domain/` y `src/application/` no dependen de
ningún framework ni servicio externo (Constitución, Principio II).
"""

from datetime import datetime, timezone

import pytest

from src.application.services import (
    CreatedIncident,
    IncidentNotFoundError,
    IncidentService,
    RepositoryNotConfiguredError,
    ValidationError,
)
from src.application.ports import TriageClassifierPort
from src.domain.models import Incident, SimilarIncidentMatch, TriageResult
from src.domain.sla_calculator import (
    business_seconds_between,
    evaluate_sla_status,
    get_sla_rule_for_severity,
)
from src.domain.triage_rules import classify_incident_report, group_duplicates
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository

# =============================================================================
# 1. src/domain/sla_calculator.py — horario hábil (P2/P3) vs. 24/7 (P0/P1)
# =============================================================================

d = datetime  # alias local para las fechas de referencia (calendario 2026)

# (descripción, severidad, estado, creado, resuelto, referencia,
#  elapsed esperado, is_breached esperado, requires_escalation esperado)
_SLA_CASOS = [
    pytest.param(
        "P2 cruce de fin de semana (vie 17:00 -> lun 09:00): el fin de semana no cuenta",
        "P2", "OPEN", d(2026, 11, 6, 17, 0), None, d(2026, 11, 9, 9, 0),
        120, False, False, id="p2_cruce_fin_de_semana",
    ),
    pytest.param(
        "P2 creado en sabado (sab 10:00 -> lun 08:30): el propio sabado no cuenta",
        "P2", "OPEN", d(2026, 11, 7, 10, 0), None, d(2026, 11, 9, 8, 30),
        30, False, False, id="p2_creado_en_sabado",
    ),
    pytest.param(
        "P3 solo fin de semana (sab 09:00 -> dom 18:00): cero minutos habiles",
        "P3", "OPEN", d(2026, 11, 7, 9, 0), None, d(2026, 11, 8, 18, 0),
        0, False, False, id="p3_solo_fin_de_semana_cero_minutos",
    ),
    pytest.param(
        "P2 creado antes de abrir (lun 06:30 -> 09:00): solo cuenta desde las 08:00",
        "P2", "OPEN", d(2026, 11, 9, 6, 30), None, d(2026, 11, 9, 9, 0),
        60, False, False, id="p2_creado_antes_de_abrir",
    ),
    pytest.param(
        "P2 creado despues de cerrar (lun 19:30 -> mar 08:45): no cuenta tras las 18:00",
        "P2", "OPEN", d(2026, 11, 9, 19, 30), None, d(2026, 11, 10, 8, 45),
        45, False, False, id="p2_creado_despues_de_cerrar",
    ),
    pytest.param(
        "P2 dia habil completo (lun 08:00 -> 18:00): 600 min = limite diario Y SLA vencido",
        "P2", "OPEN", d(2026, 11, 9, 8, 0), None, d(2026, 11, 9, 18, 0),
        600, True, True, id="p2_dia_habil_completo_600min",
    ),
    pytest.param(
        "P1 24/7 el mismo cruce de fin de semana SI cuenta completo (vie 17:00 -> lun 09:00)",
        "P1", "OPEN", d(2026, 11, 6, 17, 0), None, d(2026, 11, 9, 9, 0),
        3840, True, True, id="p1_24x7_cuenta_fin_de_semana_completo",
    ),
    pytest.param(
        "P0 24/7 viernes tarde (17:00 -> 17:50): bajo el umbral de 60 min",
        "P0", "OPEN", d(2026, 11, 6, 17, 0), None, d(2026, 11, 6, 17, 50),
        50, False, True, id="p0_24x7_bajo_umbral",
    ),
    pytest.param(
        "P2 justo antes del umbral de escalamiento (359 de 480, ratio 0.75 -> 360)",
        "P2", "OPEN", d(2026, 11, 9, 8, 0), None, d(2026, 11, 9, 13, 59),
        359, False, False, id="p2_359_min_justo_antes_del_umbral",
    ),
    pytest.param(
        "P2 exacto en el umbral de escalamiento (360 de 480): >= dispara escalamiento",
        "P2", "OPEN", d(2026, 11, 9, 8, 0), None, d(2026, 11, 9, 14, 0),
        360, False, True, id="p2_360_min_exacto_en_el_umbral",
    ),
    pytest.param(
        "P2 exacto en el limite de SLA (480 min): escalado pero NO vencido (> estricto)",
        "P2", "OPEN", d(2026, 11, 9, 8, 0), None, d(2026, 11, 9, 16, 0),
        480, False, True, id="p2_480_min_limite_sla_no_vencido",
    ),
    pytest.param(
        "Truncado a minuto entero (vie 17:59:30 -> lun 08:00:30): 30s+30s = 1 min, no 0",
        "P2", "OPEN", d(2026, 11, 6, 17, 59, 30), None, d(2026, 11, 9, 8, 0, 30),
        1, False, False, id="p2_truncado_a_un_minuto",
    ),
]


@pytest.mark.parametrize(
    "descripcion,severidad,estado,creado,resuelto,referencia,min_esperado,breach_esperado,escala_esperada",
    _SLA_CASOS,
)
def test_sla_business_hours_vs_24x7(
    descripcion, severidad, estado, creado, resuelto, referencia,
    min_esperado, breach_esperado, escala_esperada,
):
    incident = Incident(
        "EDGE", descripcion, "edge", severidad, estado, creado, resuelto,
    )
    evaluacion = evaluate_sla_status(incident, reference_time=referencia)
    assert evaluacion.elapsed_minutes == min_esperado, descripcion
    assert evaluacion.is_breached is breach_esperado, descripcion
    assert evaluacion.requires_escalation is escala_esperada, descripcion


def test_sla_resolved_detiene_el_reloj_en_resolved_at_no_en_reference_time():
    """`resolved_at` fija el fin del cómputo; lo que pase después en `reference_time` no cuenta."""
    incident = Incident(
        "EDGE", "t", "edge", "P2", "RESOLVED",
        created_at=d(2026, 11, 6, 17, 0), resolved_at=d(2026, 11, 9, 8, 30),
    )
    evaluacion = evaluate_sla_status(incident, reference_time=d(2026, 11, 20, 12, 0))
    assert evaluacion.elapsed_minutes == 90


def test_sla_requires_escalation_es_independiente_de_is_breached_cuando_abierto():
    """Mismos tiempos que `p2_480_min_limite_sla_no_vencido`: escalado=True, vencido=False."""
    incident = Incident(
        "EDGE", "t", "edge", "P2", "OPEN", created_at=d(2026, 11, 9, 8, 0),
    )
    evaluacion = evaluate_sla_status(incident, reference_time=d(2026, 11, 9, 16, 0))
    assert evaluacion.is_breached is False
    assert evaluacion.requires_escalation is True


def test_sla_requires_escalation_se_apaga_al_resolver_con_el_mismo_tiempo_transcurrido():
    """Mutación de negocio (señal d): mismos 480 min hábiles que el caso anterior, pero
    RESOLVED en vez de OPEN. Si alguien invierte `status != "RESOLVED"` por `==`, esta
    prueba lo detecta (pasaría a requires_escalation=True indebidamente)."""
    incident = Incident(
        "EDGE", "t", "edge", "P2", "RESOLVED",
        created_at=d(2026, 11, 9, 8, 0), resolved_at=d(2026, 11, 9, 16, 0),
    )
    evaluacion = evaluate_sla_status(incident, reference_time=d(2026, 12, 1, 0, 0))
    assert evaluacion.requires_escalation is False


def test_sla_remaining_minutes_puede_ser_negativo_cuando_vencido():
    incident = Incident("EDGE", "t", "edge", "P0", "OPEN", created_at=d(2026, 11, 6, 17, 0))
    evaluacion = evaluate_sla_status(incident, reference_time=d(2026, 11, 6, 18, 5))
    assert evaluacion.remaining_minutes == -5


@pytest.mark.parametrize(
    "nombre,incident,referencia",
    [
        pytest.param(
            "referencia anterior a la creacion",
            Incident("EDGE", "t", "edge", "P2", "OPEN", d(2026, 11, 9, 9, 0)),
            d(2026, 11, 9, 8, 0),
            id="referencia_antes_de_crear",
        ),
        pytest.param(
            "reference_time con tzinfo",
            Incident("EDGE", "t", "edge", "P2", "OPEN", d(2026, 11, 9, 9, 0)),
            d(2026, 11, 9, 10, 0, tzinfo=timezone.utc),
            id="reference_time_con_tzinfo",
        ),
        pytest.param(
            "created_at con tzinfo",
            Incident("EDGE", "t", "edge", "P2", "OPEN", d(2026, 11, 9, 9, 0, tzinfo=timezone.utc)),
            d(2026, 11, 9, 10, 0),
            id="created_at_con_tzinfo",
        ),
        pytest.param(
            "severidad invalida",
            Incident("EDGE", "t", "edge", "P9", "OPEN", d(2026, 11, 9, 9, 0)),
            d(2026, 11, 9, 10, 0),
            id="severidad_invalida",
        ),
    ],
)
def test_sla_rechaza_contratos_invalidos_con_valueerror(nombre, incident, referencia):
    with pytest.raises(ValueError):
        evaluate_sla_status(incident, reference_time=referencia)


def test_get_sla_rule_for_severity_invalida_lanza_valueerror_directo():
    with pytest.raises(ValueError, match="P9"):
        get_sla_rule_for_severity("P9")


def test_business_seconds_between_fin_de_semana_completo_es_cero():
    """Función pura: sábado 00:00 a lunes 00:00 no tiene ningún segundo hábil."""
    segundos = business_seconds_between(d(2026, 11, 7, 0, 0), d(2026, 11, 9, 0, 0))
    assert segundos == 0.0


def test_business_seconds_between_un_dia_habil_completo_son_36000_segundos():
    """10 horas (08:00-18:00) * 3600 = 36000 s, el mismo límite diario de 600 min."""
    segundos = business_seconds_between(d(2026, 11, 9, 0, 0), d(2026, 11, 10, 0, 0))
    assert segundos == 36000.0


# =============================================================================
# 2. src/domain/triage_rules.py — todas las rutas de síntoma/alcance/componente/equipo
# =============================================================================


def test_triage_data_exposure_es_siempre_p0_auth_identity_security_iam():
    r = classify_incident_report(
        "INC-1",
        "El reporte expone el company_id de otras empresas a usuarios no autorizados.",
    )
    assert r.symptom_category == "data_exposure"
    assert r.severity == "P0"
    assert r.component == "auth-identity"
    assert r.recommended_team == "Security-IAM"
    assert r.duplicate_group_key == "auth-identity:data_exposure"


def test_triage_data_exposure_se_mantiene_p0_aunque_el_alcance_sea_individual():
    """Regla explícita de `_adjust_severity`: data_exposure nunca se ajusta por alcance."""
    r = classify_incident_report(
        "INC-2", "Mi cuenta ve el company_id de otras empresas en su reporte.",
    )
    assert r.impact_scope == "individual"
    assert r.severity == "P0"


def test_triage_outage_por_codigo_http_component_por_palabra_clave_pago():
    r = classify_incident_report(
        "INC-3", "El gateway de pagos devuelve 502 para todos los comercios.",
    )
    assert r.symptom_category == "outage"
    assert r.component == "payments-gateway"
    assert r.severity == "P0"
    assert r.recommended_team == "Backend-Core"


def test_triage_outage_por_no_responde_component_database_cluster_equipo_dba():
    r = classify_incident_report(
        "INC-4", "La base de datos esta caida y no responde a ninguna consulta.",
    )
    assert r.symptom_category == "outage"
    assert r.component == "database-cluster"
    assert r.recommended_team == "Data-DBA"


def test_triage_certificado_por_vencer_sin_romper_sigue_siendo_cert_expiry_p3():
    r = classify_incident_report(
        "INC-5",
        "El certificado TLS vence en 3 dias y el equipo quiere renovarlo con anticipacion.",
    )
    assert r.symptom_category == "cert_expiry"
    assert r.severity == "P3"
    assert r.component == "infra-certificates"
    assert r.recommended_team == "Platform-SRE"


def test_triage_certificado_ya_vencido_escala_a_outage_p0_no_cert_expiry():
    """Rama crítica: un certificado YA roto es una caída (P0), no un recordatorio (P3)."""
    r = classify_incident_report(
        "INC-6",
        "El certificado SSL ya vencio y el sitio dejo de cargar para los clientes.",
    )
    assert r.symptom_category == "outage"
    assert r.severity == "P0"
    assert r.component == "infra-certificates"
    assert r.duplicate_group_key == "infra-certificates:outage"


def test_triage_capacidad_por_porcentaje_component_database_cluster():
    r = classify_incident_report(
        "INC-7",
        "El pool de conexiones esta al 92% de uso y varias consultas quedan en cola.",
    )
    assert r.symptom_category == "capacity"
    assert r.severity == "P1"
    assert r.component == "database-cluster"
    assert r.recommended_team == "Data-DBA"


def test_triage_timeout_con_pista_de_base_de_datos_es_capacidad_no_latencia():
    """Rama especial: `timeout` + vocabulario de BD se clasifica como `capacity`, aunque
    `timeout` también dispare el patrón de `latency` si se revisara en otro orden."""
    r = classify_incident_report(
        "INC-8", "Las consultas a PostgreSQL estan devolviendo timeout de forma intermitente.",
    )
    assert r.symptom_category == "capacity"
    assert r.component == "database-cluster"


def test_triage_access_blocked_alcance_global_equipo_security_iam():
    r = classify_incident_report(
        "INC-9",
        "Todos los usuarios estan bloqueados y no pueden restablecer su contrasena tras la ultima actualizacion.",
    )
    assert r.symptom_category == "access_blocked"
    assert r.impact_scope == "global"
    assert r.severity == "P2"
    assert r.component == "auth-identity"
    assert r.recommended_team == "Security-IAM"


def test_triage_latencia_sin_pista_de_bd_component_por_defecto_reporting_api():
    r = classify_incident_report(
        "INC-10",
        "El dashboard de reportes historicos tarda 15 segundos en cargar para todos los analistas.",
    )
    assert r.symptom_category == "latency"
    assert r.component == "reporting-api"
    assert r.recommended_team == "Backend-Core"


def test_triage_ui_cosmetic_component_forzado_gana_a_palabra_clave_de_pago():
    """`_COMPONENT_BY_SYMPTOM` fuerza `frontend-ui` aunque el texto mencione "pago"."""
    r = classify_incident_report(
        "INC-11",
        "El boton de pago tiene un color incorrecto y el texto se ve desalineado en el formulario.",
    )
    assert r.symptom_category == "ui_cosmetic"
    assert r.component == "frontend-ui"
    assert r.severity == "P3"
    assert r.recommended_team == "Backend-Core"


def test_triage_sin_ningun_patron_cae_en_other_component_por_defecto():
    r = classify_incident_report(
        "INC-12",
        "El equipo de soporte reviso el ticket y no encontro ninguna anomalia tecnica relevante.",
    )
    assert r.symptom_category == "other"
    assert r.component == "reporting-api"
    assert r.severity == "P3"
    assert r.recommended_team == "Backend-Core"


def test_triage_alcance_staging_reduce_un_outage_critico_de_p0_a_p2():
    """Mutación de negocio (señal d): mismo síntoma outage que en INC-3/INC-4 (P0), pero
    en staging el techo de severidad es P2. Si se invierte la condición de alcance, esta
    prueba falla (quedaría en P0)."""
    r = classify_incident_report(
        "INC-13", "En el entorno de staging el servicio de reportes no responde a ninguna peticion.",
    )
    assert r.impact_scope == "staging"
    assert r.symptom_category == "outage"
    assert r.severity == "P2"


def test_triage_alcance_individual_tambien_reduce_outage_de_p0_a_p2():
    r = classify_incident_report(
        "INC-14", "Mi reporte de ventas no responde y la pantalla se queda en blanco.",
    )
    assert r.impact_scope == "individual"
    assert r.symptom_category == "outage"
    assert r.severity == "P2"


def test_triage_alcance_individual_no_sube_un_sintoma_ya_menos_severo_que_p2():
    """Contraparte de la prueba anterior: un síntoma P3 (menos severo que P2) NO se toca,
    el ajuste de alcance solo limita hacia abajo severidades P0/P1."""
    r = classify_incident_report(
        "INC-15", "Mi reporte tiene un boton de color incorrecto y se ve desalineado.",
    )
    assert r.impact_scope == "individual"
    assert r.symptom_category == "ui_cosmetic"
    assert r.severity == "P3"


def test_group_duplicates_solo_incluye_grupos_con_dos_o_mas_incidentes():
    resultados = [
        classify_incident_report("INC-A", "El gateway de pagos devuelve 502 para todos los comercios."),
        classify_incident_report("INC-B", "La pasarela de pagos no responde, error 503 en todos los cobros."),
        classify_incident_report("INC-C", "El boton de color de perfil se ve desalineado."),
    ]
    grupos = group_duplicates(resultados)
    assert grupos == {"payments-gateway:outage": ["INC-A", "INC-B"]}


# =============================================================================
# 3. src/application/services.py — errores de contrato y orquestación
# =============================================================================


@pytest.fixture
def repo() -> SQLiteIncidentRepository:
    return SQLiteIncidentRepository(":memory:")


@pytest.fixture
def service(repo) -> IncidentService:
    return IncidentService(repo)


OUTAGE_TEXT = "El gateway de pagos devuelve HTTP 502 para todos los comercios."


@pytest.mark.parametrize(
    "incident_id,raw_text,fragmento_esperado",
    [
        pytest.param("   ", OUTAGE_TEXT, "incident_id no puede estar vacío", id="incident_id_solo_espacios"),
        pytest.param("INC-1", "   ", "raw_text no puede estar vacío", id="raw_text_solo_espacios"),
        pytest.param(
            "I" * 101, OUTAGE_TEXT, "excede el máximo de 100", id="incident_id_101_chars_excede",
        ),
        pytest.param(
            "INC-1", "x" * 4001, "excede el máximo de 4000", id="raw_text_4001_chars_excede",
        ),
    ],
)
def test_triage_incident_validacion_rechaza_contratos_invalidos(
    service, incident_id, raw_text, fragmento_esperado
):
    with pytest.raises(ValidationError, match=fragmento_esperado):
        service.triage_incident(incident_id, raw_text)


def test_triage_incident_acepta_el_limite_exacto_de_100_y_4000_caracteres():
    """Caso espejo del anterior: el límite exacto NO debe lanzar `ValidationError`
    (distingue `>` de `>=` en la validación de longitud)."""
    repo_local = SQLiteIncidentRepository(":memory:")
    servicio = IncidentService(repo_local)
    resultado = servicio.triage_incident("I" * 100, "x" * 4000)
    assert resultado.incident_id == "I" * 100


def test_create_incident_title_vacio_lanza_validation_error(service):
    with pytest.raises(ValidationError, match="title no puede estar vacío"):
        service.create_incident("INC-1", "   ", OUTAGE_TEXT, datetime(2026, 3, 2, 9, 0))


def test_create_incident_duplicado_lanza_validation_error_y_no_sobrescribe(service, repo):
    primero = service.create_incident(
        "INC-DUP", "Pagos caido (original)", OUTAGE_TEXT, datetime(2026, 3, 2, 9, 0)
    )
    assert isinstance(primero, CreatedIncident)

    with pytest.raises(ValidationError, match="INC-DUP"):
        service.create_incident(
            "INC-DUP", "Pagos caido (intento duplicado)", OUTAGE_TEXT, datetime(2026, 3, 2, 10, 0)
        )

    # El incidente original debe seguir intacto: el intento duplicado no debe sobrescribirlo.
    persistido = repo.get_incident("INC-DUP")
    assert persistido.title == "Pagos caido (original)"
    assert persistido.created_at == datetime(2026, 3, 2, 9, 0)


def test_evaluate_incident_sla_incidente_inexistente_lanza_incident_not_found_error(service):
    with pytest.raises(IncidentNotFoundError, match="INC-NO-EXISTE"):
        service.evaluate_incident_sla("INC-NO-EXISTE", datetime(2026, 3, 2, 10, 0))


def test_semantic_index_property_expone_lo_inyectado_en_el_constructor():
    """Getter simple, pero es el punto exacto que `factory.create_incident_service` y
    `mcp_server.__main__` reutilizan para recablear la misma memoria semántica
    (`build_server(service, semantic_search=service.semantic_index)`)."""
    doble = _FakeSemanticIndex([])
    con_memoria = IncidentService(SQLiteIncidentRepository(":memory:"), semantic_index=doble)
    sin_memoria = IncidentService(SQLiteIncidentRepository(":memory:"))

    assert con_memoria.semantic_index is doble
    assert sin_memoria.semantic_index is None


class _ClasificadorConSalidaInvalida:
    """Doble de `TriageClassifierPort`: NO lanza excepción (a diferencia de
    `_BrokenClassifier` en `tests/test_spec_005_triage_agent.py`), sino que devuelve un
    `TriageResult` fuera de contrato. Ejercita la validación estructural de
    `_classify_with_safety_net` (línea `if result.severity not in get_args(...)`),
    una rama distinta del `except Exception` y hasta ahora sin ninguna prueba."""

    def __init__(self, resultado: TriageResult) -> None:
        self._resultado = resultado

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        return self._resultado


def test_triage_incident_con_severidad_invalida_del_clasificador_degrada_a_heuristica():
    salida_invalida = TriageResult(
        incident_id="INC-1", severity="P9", component="x", rationale="r",
        recommended_team="Backend-Core", duplicate_group_key="x:other",
        strategy="langgraph_agent", similar_incident_ids=("INC-A", "INC-B", "INC-C", "INC-D"),
    )
    assert isinstance(_ClasificadorConSalidaInvalida(salida_invalida), TriageClassifierPort)
    servicio = IncidentService(
        SQLiteIncidentRepository(":memory:"), _ClasificadorConSalidaInvalida(salida_invalida)
    )

    resultado = servicio.triage_incident("INC-1", OUTAGE_TEXT)

    assert resultado.strategy == "heuristic_fallback"
    assert resultado.severity in {"P0", "P1", "P2", "P3"}
    # Los similares del clasificador que falló se preservan (recortados a 3), no se descartan.
    assert resultado.similar_incident_ids == ("INC-A", "INC-B", "INC-C")


def test_triage_incident_con_equipo_invalido_del_clasificador_degrada_a_heuristica():
    salida_invalida = TriageResult(
        incident_id="INC-1", severity="P0", component="x", rationale="r",
        recommended_team="Equipo-Inventado", duplicate_group_key="x:other",
        strategy="langgraph_agent",
    )
    servicio = IncidentService(
        SQLiteIncidentRepository(":memory:"), _ClasificadorConSalidaInvalida(salida_invalida)
    )

    resultado = servicio.triage_incident("INC-1", OUTAGE_TEXT)

    assert resultado.strategy == "heuristic_fallback"
    assert resultado.recommended_team in {
        "Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM",
    }


def test_evaluate_incident_sla_strip_el_id_antes_de_buscar(service):
    """El `incident_id` se busca tras `.strip()`: con espacios alrededor debe encontrarlo igual."""
    service.create_incident("INC-STRIP", "t", OUTAGE_TEXT, datetime(2026, 3, 2, 9, 0))
    evaluacion = service.evaluate_incident_sla("  INC-STRIP  ", datetime(2026, 3, 2, 9, 30))
    assert evaluacion.incident_id == "INC-STRIP"


# --- search_similar_incidents / RepositoryNotConfiguredError -------------------


class _FakeSemanticIndex:
    """Doble de `IncidentSemanticSearchPort`: registra los kwargs recibidos y devuelve
    una lista fija de `SimilarIncidentMatch`, sin reimplementar ninguna regla de filtrado."""

    def __init__(self, matches: list[SimilarIncidentMatch]) -> None:
        self._matches = matches
        self.calls: list[tuple] = []

    def search_similar(
        self, query_text, limit=5, only_open=True, exclude_incident_id=None, min_similarity=0.45
    ) -> list[SimilarIncidentMatch]:
        self.calls.append((query_text, limit, only_open, exclude_incident_id, min_similarity))
        return self._matches

    def index_incident(self, *args, **kwargs) -> None:  # pragma: no cover
        pass


def test_search_similar_incidents_sin_memoria_semantica_lanza_repository_not_configured_error(
    service,
):
    """`semantic_index=None` (valor por defecto del constructor): el servicio no debe
    delegar en `None` ni devolver una lista vacía silenciosa, debe fallar explícito."""
    with pytest.raises(RepositoryNotConfiguredError):
        service.search_similar_incidents("gateway de pagos 502")


def test_search_similar_incidents_delega_en_el_puerto_y_reenvia_los_kwargs_exactos(repo):
    match = SimilarIncidentMatch("INC-1001", "t", "payments-gateway", "OPEN", 0.9, "s")
    doble = _FakeSemanticIndex([match])
    servicio = IncidentService(repo, semantic_index=doble)

    resultado = servicio.search_similar_incidents(
        "gateway de pagos 502", limit=3, only_open=False, exclude_incident_id="INC-9", min_similarity=0.6
    )

    assert resultado == [match]
    assert doble.calls == [("gateway de pagos 502", 3, False, "INC-9", 0.6)]


def test_search_similar_incidents_usa_los_valores_por_defecto_del_puerto(repo):
    """Sin pasar `limit`/`only_open`/`min_similarity`, deben llegar los defaults del
    puerto (5, True, None, 0.45), no un valor inventado por el servicio."""
    doble = _FakeSemanticIndex([])
    servicio = IncidentService(repo, semantic_index=doble)

    servicio.search_similar_incidents("texto cualquiera")

    assert doble.calls == [("texto cualquiera", 5, True, None, 0.45)]
