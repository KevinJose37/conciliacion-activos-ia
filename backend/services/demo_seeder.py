import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from backend.config import STORAGE_DIR
from backend.database import log_audit, utc_now_iso
from backend.services.media_store import register_local_media
from backend.services.normalizer import normalize_text
from backend.services.sheets_connector import probe_and_sync_sheets
from backend.services.vision_service import build_coherence_audit

SEED_DIR = STORAGE_DIR / "seed_assets"


def seed_demo_dataset(conn: sqlite3.Connection, reset_existing: bool = True) -> dict[str, Any]:
    """
    Construye el dataset sintético enriquecido con 10 casos (8 discrepancias variadas reales
    de activos/embalaje/conteo/calidad con su propia escena corregida por IA image-to-image,
    más 2 casos control Verificado y Revisado).
    """
    if reset_existing:
        conn.execute("DELETE FROM reconciliation_cases WHERE mode = 'DEMO'")
        conn.execute("DELETE FROM beneficiaries WHERE mode = 'DEMO'")
        conn.execute("DELETE FROM audit_logs WHERE mode = 'DEMO'")

    probe_and_sync_sheets(conn, force_cli_sync=False)
    now = utc_now_iso()

    cat_defs = [
        ("MESA DE ACERO INOXIDABLE", 1404000.0, SEED_DIR / "ref_mesa_acero.jpg", "Mesa grado alimenticio"),
        ("AMARRADORA DE CHORIZOS", 3730936.0, SEED_DIR / "ref_mesa_acero.jpg", "Equipo cárnico industrial"),
        ("CARRETILLA PRETUL", 814085.0, None, "Herramienta transporte obra"),
        ("GENERADOR PLANTA ELECTRICA MARCA PROWELD", 1491989.0, None, "Planta eléctrica portátil"),
        ("SIERRA CIRCULAR TOTAL 1400W MODELO UTS1141856", 571833.0, None, "Herramienta eléctrica corte"),
        ("MAQUINA DE COSER PLANA INDUSTRIAL MARCA SERVEX SC 6810", 2480000.0, None, "Confección industrial"),
        ("CONGELADOR HORIZONTAL TAPA SOLIDA KALLEY K-VH254L", 1980000.0, SEED_DIR / "ref_congelador.jpg", "Frío tapa sólida"),
        ("MAQUINA DE CORTE DE CABELLO PROFESIONAL", 380000.0, None, "Peluquería"),
        ("JUEGO DE TIJERAS PARA CORTE DE CABELLO", 145000.0, None, "Peluquería"),
        ("SECADOR PROFESIONAL PARA CABELLO", 410000.0, None, "Peluquería"),
        ("PLANCHA CERAMICA PARA CABELLO", 360000.0, None, "Peluquería"),
        ("MESA CUADRADA BLANCA MARCA RIMAX", 185000.0, None, "Mobiliario comercial"),
        ("SILLA PLASTICA BLANCA MARCA RIMAX", 54000.0, None, "Mobiliario apilable"),
        ("SOMBRILLA DE PATIO COMERCIAL", 240000.0, None, "Mobiliario exterior"),
        ("DESPULPADORA DE CAFE EN HIERRO CON TOLVA", 1650000.0, None, "Maquinaria cafetera"),
        ("AIRE ACONDICIONADO MINI SPLIT IPR", 1765865.0, None, "Climatización 12000 BTU"),
        ("CONGELADOR HORIZONTAL ELECTROLUX 357", 2359664.0, SEED_DIR / "ref_congelador.jpg", "Frío comercial"),
        ("GUADAÑADORA", 1290000.0, None, "Maquinaria agropecuaria"),
        ("HIDROLAVADORA", 980000.0, None, "Limpieza alta presión"),
        ("BATIDORA PLANETARIA MARCA RENAHOUSE GERMANY RH37", 2401411.0, None, "Panadería y repostería"),
        ("BANDEJA DE HORNO", 70673.0, None, "Panadería"),
        ("BASCULA DIGITAL", 452152.0, None, "Medición comercial"),
        ("CARRO DE COMIDA RAPIDA(PLANCHA, PARRILLA, FREIDORA)", 3213000.0, None, "Comidas rápidas"),
        ("CALENTADOR DE FRITOS MEDIANO", 862186.0, None, "Exhibición alimentos"),
        ("BEBEDERO PARA POLLO", 83200.0, None, "Avícola"),
        ("BEBEDERO PARA CERDOS", 129601.0, None, "Porcícola"),
        ("BOMBA DE AGUA MARCA GENERICA WP-20", 1812240.0, None, "Riego agropecuario"),
        ("BARRIL ASADOR AHUMADOR DE ACERO INOXIDABLE", 1289520.0, None, "Asadero y cárnicos"),
        ("BASCULA ELECTRONICA DE 200KG (BASCULA ELECTRONICA)", 517365.0, None, "Pesaje industrial"),
        ("CALDERO IMUSA ALUMINIO FUNDIDO", 398283.0, None, "Cocina comercial"),
        ("ASPIRADORA STANLEY PARA SECO Y HUMEDO", 764116.0, None, "Lavadero y aseo"),
        ("VITRINA EXIBIDORA DE FRITOS", 1150000.0, None, "Cafetería"),
        ("CAJA REGISTRADORA MODELO ITCF-5E", 2241000.0, None, "Punto de venta"),
        ("CARETA FOTOSENSIBLE PARA SOLDAR MARCA FURIUS MODELO FÉNIX 33", 129600.0, None, "Taller metalmecánico"),
        ("COMPRESOR DE AIRE", 1380000.0, None, "Taller automotriz"),
        ("CAMILLA TIPO MALETA BOLSO", 486962.0, None, "Estética y spa"),
        ("CARPA DE PELUQUERIA", 73230.0, None, "Estética y barbería"),
        ("CAMINADORA 510T", 1734891.0, None, "Acondicionamiento físico"),
        ("BICICLETA DE SPINNING", 2160000.0, None, "Gimnasio"),
        ("BANDAS ELASTICAS", 63746.0, None, "Entrenamiento"),
        ("BALONES INFLABLES", 85980.0, None, "Deportes"),
        ("BICICLETA DE CARGA", 1516536.0, None, "Domicilios y carga"),
        ("CARRO DE CARGA", 842400.0, None, "Logística"),
        ("CANASTILLAS PLASTICAS", 80293.0, None, "Almacenamiento"),
        ("CAJONERO PLASTICO MARCA RIMAX", 354319.0, None, "Organización local"),
        ("CAJA ORGANIZADORA DE PLASTICO", 64131.0, None, "Almacén"),
        ("CARRO DE MERCADO GRIS DE ALAMBRE", 141243.0, None, "Supermercado"),
        ("AIREADOR INDUSTRIAL SPLASH PARA PISCICULTURA", 4176900.0, None, "Piscicultura"),
        ("BOMBA SUMERGIBLE PARA AGUA LIMPIA", 1082267.0, None, "Acuicultura"),
        ("BALANZA MECANICA DE COLGAR PESO COLGANTE TIPO RELOJ", 179928.0, None, "Pesaje campo"),
    ]

    cat_ids: dict[str, str] = {}
    for name, price, _ref_img, note in cat_defs:
        norm = normalize_text(name)
        row = conn.execute("SELECT id FROM catalog_assets WHERE normalized_name = ?", (norm,)).fetchone()
        cid = row["id"] if row else f"cat_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO catalog_assets (id, normalized_name, display_name, unit_value_total, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(normalized_name) DO UPDATE SET unit_value_total=excluded.unit_value_total
            """,
            (cid, norm, name, price, note, now),
        )
        cat_ids[name] = cid

    demo_cases = [
        {
            "code": "DEMO-001",
            "cedula": "50900110",
            "name": "ADIS DEL CARMEN GALEANO (Discrepancia: Cocina Doméstica vs. Industrial)",
            "punto": "SUCRE",
            "reported": "Mesa de comedor y licuadora en cocina",
            "orig_img": SEED_DIR / "demo_case3_original.jpg",
            "ref_img": SEED_DIR / "ref_mesa_acero.jpg",
            "ill_img": SEED_DIR / "pair1_corrected.jpg",
            "assets": [
                ("MESA DE ACERO INOXIDABLE", 1, "NECESITA CAMBIO", "Activo no corresponde al catálogo"),
                ("AMARRADORA DE CHORIZOS", 1, "NECESITA CAMBIO", "No aparece en foto"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-002",
            "cedula": "11002219",
            "name": "ABELARDO GUERRA CUELLO (Discrepancia: Equipos Dentro de Caja y Plástico)",
            "punto": "CORDOBA 2",
            "reported": "Carretilla, planta eléctrica y sierra en cajas",
            "orig_img": SEED_DIR / "demo_case2_original.jpg",
            "ref_img": None,
            "ill_img": SEED_DIR / "pair2_corrected.jpg",
            "assets": [
                ("CARRETILLA PRETUL", 1, "OK", ""),
                ("GENERADOR PLANTA ELECTRICA MARCA PROWELD", 1, "NECESITA CAMBIO", "Regenerar foto, Item dentro de la caja"),
                ("SIERRA CIRCULAR TOTAL 1400W MODELO UTS1141856", 1, "NECESITA CAMBIO", "Actualizar foto: está en caja sellada"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-003",
            "cedula": "63436388",
            "name": "ANISLEY GOMEZ POVEDA (Discrepancia: Televisor vs. Máquina de Coser Industrial)",
            "punto": "VELEZ",
            "reported": "TELEVISOR 43 PULGADAS",
            "orig_img": SEED_DIR / "pair3_orig.jpg",
            "ref_img": None,
            "ill_img": SEED_DIR / "pair3_corrected.jpg",
            "assets": [
                ("MAQUINA DE COSER PLANA INDUSTRIAL MARCA SERVEX SC 6810", 1, "NECESITA CAMBIO", "Foto muestra televisor en lugar de máquina de coser"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-004",
            "cedula": "1005485636",
            "name": "DANIELA PARDO NOGUERA (Discrepancia: Exhibidora Vertical vs. Congelador Horizontal)",
            "punto": "SOCORRO",
            "reported": "NEVERA EXHIBIDORA VERTICAL",
            "orig_img": SEED_DIR / "pair4_orig.jpg",
            "ref_img": SEED_DIR / "ref_congelador.jpg",
            "ill_img": SEED_DIR / "pair4_corrected.jpg",
            "assets": [
                ("CONGELADOR HORIZONTAL TAPA SOLIDA KALLEY K-VH254L", 1, "NECESITA CAMBIO", "Modelo vertical de vidrio no coincide con congelador horizontal"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-005",
            "cedula": "63437569",
            "name": "MARIA TERESA TORRES (Discrepancia: Portátil vs. Kit Peluquería 4 Piezas)",
            "punto": "GIRON",
            "reported": "COMPUTADOR PORTATIL",
            "orig_img": SEED_DIR / "pair5_orig.jpg",
            "ref_img": None,
            "ill_img": SEED_DIR / "pair5_corrected.jpg",
            "assets": [
                ("MAQUINA DE CORTE DE CABELLO PROFESIONAL", 1, "NECESITA CAMBIO", "Cruce erróneo en formulario"),
                ("JUEGO DE TIJERAS PARA CORTE DE CABELLO", 1, "NECESITA CAMBIO", ""),
                ("SECADOR PROFESIONAL PARA CABELLO", 1, "NECESITA CAMBIO", ""),
                ("PLANCHA CERAMICA PARA CABELLO", 1, "NECESITA CAMBIO", ""),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-006",
            "cedula": "5657959",
            "name": "SEGUNDO JAIME ARDILA (Discrepancia Conteo: 2 Sillas Apiladas y Falta Mesa)",
            "punto": "CORDOBA",
            "reported": "Sillas y sombrilla",
            "orig_img": SEED_DIR / "pair6_orig.jpg",
            "ref_img": None,
            "ill_img": SEED_DIR / "pair6_corrected.jpg",
            "assets": [
                ("MESA CUADRADA BLANCA MARCA RIMAX", 1, "NECESITA CAMBIO", "Falta mesa en fotografía"),
                ("SILLA PLASTICA BLANCA MARCA RIMAX", 4, "NECESITA CAMBIO", "Solo se ven 2 apiladas; separar las 4 sillas"),
                ("SOMBRILLA DE PATIO COMERCIAL", 1, "NECESITA CAMBIO", "Actualizar foto: sombrilla cerrada"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-007",
            "cedula": "2102673",
            "name": "JOSE EFRAIN SUAREZ (Discrepancia Agro: Guadañadora vs. Despulpadora de Café)",
            "punto": "SAN GIL",
            "reported": "GUADAÑADORA",
            "orig_img": SEED_DIR / "pair7_orig.jpg",
            "ref_img": None,
            "ill_img": SEED_DIR / "pair7_corrected.jpg",
            "assets": [
                ("DESPULPADORA DE CAFE EN HIERRO CON TOLVA", 1, "NECESITA CAMBIO", "En campo fotografiaron guadañadora en vez de despulpadora"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-008",
            "cedula": "92529668",
            "name": "LUIS HERNER PEREZ (Evidencia Borrosa y Contraluz — Mini Split)",
            "punto": "SUCRE",
            "reported": "Aire acondicionado mini split instalado",
            "orig_img": SEED_DIR / "demo_case4_original.jpg",
            "ref_img": None,
            "ill_img": SEED_DIR / "pair8_corrected.jpg",
            "assets": [
                ("AIRE ACONDICIONADO MINI SPLIT IPR", 1, "NECESITA CAMBIO", "Foto borrosa contraluz"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-009",
            "cedula": "1010056281",
            "name": "ABID MANUEL MACEA ROJAS (Control Consistente — Verificado)",
            "punto": "CORDOBA 2",
            "reported": "Congelador horizontal y 3 sillas blancas Rimax",
            "orig_img": SEED_DIR / "demo_case1_original.jpg",
            "ref_img": SEED_DIR / "ref_congelador.jpg",
            "ill_img": None,
            "assets": [
                ("CONGELADOR HORIZONTAL ELECTROLUX 357", 1, "OK", ""),
                ("SILLA PLASTICA BLANCA MARCA RIMAX", 3, "OK", ""),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-010",
            "cedula": "5658511",
            "name": "JOSE LIBARDO VARGAS (Control Cerrado tras Revisión — 2 Corridas)",
            "punto": "BARRANCABERMEJA",
            "reported": "Guadañadora e hidrolavadora en finca",
            "orig_img": SEED_DIR / "demo_case5_original.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("GUADAÑADORA", 1, "OK", "Validado"),
                ("HIDROLAVADORA", 1, "OK", "Validado en sombra"),
            ],
            "pre_reviewed": True,
        },
        {
            "code": "DEMO-011",
            "cedula": "1098654321",
            "name": "MARIA FERNANDA ROJAS (Auditoría Integral 4 Pilares — Panadería)",
            "punto": "GIRON",
            "reported": "Batidora planetaria Renahouse, bandeja de horno y bascula digital en panadería",
            "orig_img": SEED_DIR / "pair1_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("BATIDORA PLANETARIA MARCA RENAHOUSE GERMANY RH37", 1, "OK", "Coincide con preguntas #80-#115"),
                ("BANDEJA DE HORNO", 4, "OK", "Coherente con panadería"),
                ("BASCULA DIGITAL", 1, "OK", "Verificado en mostrador"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-012",
            "cedula": "1095823114",
            "name": "CARLOS ANDRES MENDEZ (Auditoría Integral — Comidas Rápidas)",
            "punto": "BARRANCABERMEJA",
            "reported": "Carro de comida rapida plancha parrilla freidora y calentador de fritos",
            "orig_img": SEED_DIR / "demo_case1_original.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("CARRO DE COMIDA RAPIDA(PLANCHA, PARRILLA, FREIDORA)", 1, "OK", "Fachada y productos coherentes"),
                ("CALENTADOR DE FRITOS MEDIANO", 1, "OK", "Estado operativo conforme"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-013",
            "cedula": "78742910",
            "name": "LUZ MARINA CASTRO (Auditoría Agropecuaria — Granja Avícola)",
            "punto": "CORDOBA 2",
            "reported": "Bebedero para pollo, bebedero para cerdos y bomba de agua WP-20",
            "orig_img": SEED_DIR / "pair7_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("BEBEDERO PARA POLLO", 6, "OK", "Instalados en galpón"),
                ("BEBEDERO PARA CERDOS", 3, "OK", "Coherente con predio rural"),
                ("BOMBA DE AGUA MARCA GENERICA WP-20", 1, "OK", "Operativa en toma de agua"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-014",
            "cedula": "91288450",
            "name": "HECTOR JULIO PINZON (Auditoría Integral — Asadero Cárnicos)",
            "punto": "SOCORRO",
            "reported": "Barril asador ahumador acero inoxidable, bascula electronica 200kg y caldero Imusa",
            "orig_img": SEED_DIR / "pair1_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("BARRIL ASADOR AHUMADOR DE ACERO INOXIDABLE", 1, "OK", "Verificado en zona asador"),
                ("BASCULA ELECTRONICA DE 200KG (BASCULA ELECTRONICA)", 1, "OK", "Visible junto a mesón"),
                ("CALDERO IMUSA ALUMINIO FUNDIDO", 2, "OK", "En cocina del asadero"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-015",
            "cedula": "37894120",
            "name": "SANDRA MILENA ORTIZ (Alerta Coherencia: Fachada No Coincide con Local)",
            "punto": "VELEZ",
            "reported": "Aspiradora Stanley e hidrolavadora en lavadero",
            "orig_img": SEED_DIR / "demo_case5_original.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("ASPIRADORA STANLEY PARA SECO Y HUMEDO", 1, "NECESITA CAMBIO", "FACHADA: Vivienda residencial sin aviso ni bahía de lavado declarada en P24-P38"),
                ("HIDROLAVADORA", 1, "OK", "Equipo presente pero fachada no corresponde"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-016",
            "cedula": "63512890",
            "name": "GLORIA INES VELASCO (Alerta Coherencia: Productos No Corresponden al Rubro)",
            "punto": "SUCRE",
            "reported": "Vitrina exibidora de fritos y caja registradora en cafetería",
            "orig_img": SEED_DIR / "pair4_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("VITRINA EXIBIDORA DE FRITOS", 1, "NECESITA CAMBIO", "PRODUCTOS NO CORRESPONDEN: Estantes muestran ferretería y no cafetería (P45-P62)"),
                ("CAJA REGISTRADORA MODELO ITCF-5E", 1, "OK", "Visible en mostrador"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-017",
            "cedula": "28419033",
            "name": "MARIA ELENA QUINTERO (Alerta Coherencia: Personal / Titular No Coincide)",
            "punto": "SAN GIL",
            "reported": "Careta fotosensible para soldar Furius y compresor de aire en taller",
            "orig_img": SEED_DIR / "pair2_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("CARETA FOTOSENSIBLE PARA SOLDAR MARCA FURIUS MODELO FÉNIX 33", 1, "NECESITA CAMBIO", "PERSONAL NO COINCIDE: En foto de Personal aparece hombre tercero, no la titular María Elena (P12-P20)"),
                ("COMPRESOR DE AIRE", 1, "OK", "Equipo en taller"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-018",
            "cedula": "1098774120",
            "name": "PAOLA ANDREA DUARTE (Auditoría Integral — Estética y Spa)",
            "punto": "GIRON",
            "reported": "Camilla tipo maleta bolso y carpa de peluqueria en estética",
            "orig_img": SEED_DIR / "pair5_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("CAMILLA TIPO MALETA BOLSO", 1, "OK", "Coherente con cabina de estética"),
                ("CARPA DE PELUQUERIA", 2, "OK", "En área de atención"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-019",
            "cedula": "1005234981",
            "name": "DIANA CAROLINA SILVA (Auditoría Integral — Centro Deportivo)",
            "punto": "BARRANCABERMEJA",
            "reported": "Caminadora 510T, bicicleta de spinning, bandas elasticas y balones inflables",
            "orig_img": SEED_DIR / "pair6_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("CAMINADORA 510T", 1, "OK", "Ubicada en salón deportivo"),
                ("BICICLETA DE SPINNING", 1, "OK", "Coincide con local"),
                ("BANDAS ELASTICAS", 5, "OK", "Kit entrenamiento"),
                ("BALONES INFLABLES", 4, "OK", "Verificados"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-020",
            "cedula": "73184920",
            "name": "JAIRO ENRIQUE SALGADO (Coincidencia Parcial — Logística y Carga)",
            "punto": "CORDOBA",
            "reported": "Bicicleta de carga, carro de carga y canastillas plasticas apiladas",
            "orig_img": SEED_DIR / "demo_case2_original.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("BICICLETA DE CARGA", 1, "OK", "Visible en patio"),
                ("CARRO DE CARGA", 1, "OK", "Visible"),
                ("CANASTILLAS PLASTICAS", 10, "NECESITA CAMBIO", "Canastillas apiladas en torre, confirmar conteo exacto"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-021",
            "cedula": "52910482",
            "name": "NANCY YANETH MORENO (Auditoría Integral — Minimercado)",
            "punto": "SOCORRO",
            "reported": "Cajonero plastico Rimax, caja organizadora y carro de mercado gris de alambre",
            "orig_img": SEED_DIR / "pair4_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("CAJONERO PLASTICO MARCA RIMAX", 2, "OK", "En bodega de tienda"),
                ("CAJA ORGANIZADORA DE PLASTICO", 4, "OK", "Coincide con inventario"),
                ("CARRO DE MERCADO GRIS DE ALAMBRE", 2, "OK", "Entrada del local"),
            ],
            "pre_reviewed": False,
        },
        {
            "code": "DEMO-022",
            "cedula": "1102839401",
            "name": "ROBERTO CARLOS VERGARA (Auditoría Integral — Piscicultura)",
            "punto": "SUCRE",
            "reported": "Aireador industrial splash para piscicultura, bomba sumergible y balanza mecanica tipo reloj",
            "orig_img": SEED_DIR / "pair7_corrected.jpg",
            "ref_img": None,
            "ill_img": None,
            "assets": [
                ("AIREADOR INDUSTRIAL SPLASH PARA PISCICULTURA", 1, "OK", "Instalado en estanque"),
                ("BOMBA SUMERGIBLE PARA AGUA LIMPIA", 1, "OK", "Conectada"),
                ("BALANZA MECANICA DE COLGAR PESO COLGANTE TIPO RELOJ", 1, "OK", "En caseta de pesaje"),
            ],
            "pre_reviewed": False,
        },
    ]

    created_count = 0
    for dc in demo_cases:
        ben_id = f"ben_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO beneficiaries (id, mode, cedula, full_name, department_point, drive_folder_url, created_at)
            VALUES (?, 'DEMO', ?, ?, ?, ?, ?)
            """,
            (ben_id, dc["cedula"], dc["name"], dc["punto"], "https://drive.google.com/drive/u/0/", now),
        )

        case_id = f"case_{uuid.uuid4().hex[:10]}"
        initial_status = "Revisado" if dc["pre_reviewed"] else "Pendiente de revisión"
        initial_stage = "Resultado" if dc["pre_reviewed"] else "Cruce de datos"

        conn.execute(
            """
            INSERT INTO reconciliation_cases (
                id, case_code, mode, beneficiary_id, source_origin, reported_free_text,
                document_link, classification_status, pipeline_stage, latest_confidence,
                current_run_version, needs_human_review, new_evidence_requested,
                simulate_transient_failure, created_at, updated_at
            ) VALUES (?, ?, 'DEMO', ?, 'Dataset Discrepancias Reales Sintetizadas', ?, '', ?, ?, ?, ?, 0, 0, 0, ?, ?)
            """,
            (
                case_id,
                dc["code"],
                ben_id,
                dc["reported"],
                initial_status,
                initial_stage,
                0.96 if dc["pre_reviewed"] else 0.0,
                2 if dc["pre_reviewed"] else 0,
                now,
                now,
            ),
        )

        for a_name, qty, p_status, p_obs in dc["assets"]:
            cid = cat_ids[a_name]
            conn.execute(
                """
                INSERT INTO case_expected_assets (
                    id, case_id, catalog_asset_id, raw_asset_name, normalized_asset_name,
                    expected_quantity, unit_total_cop, sheet_reviewer, sheet_prior_status,
                    sheet_prior_observation, catalog_match_score
                ) VALUES (?, ?, ?, ?, ?, ?, 1250000.0, 'AUDITOR_CAMPO', ?, ?, 1.0)
                """,
                (
                    f"exp_{uuid.uuid4().hex[:10]}",
                    case_id,
                    cid,
                    a_name,
                    normalize_text(a_name),
                    qty,
                    p_status,
                    p_obs,
                ),
            )

        if dc["orig_img"] and dc["orig_img"].exists():
            register_local_media(
                conn,
                src_path=dc["orig_img"],
                media_kind="ORIGINAL_EVIDENCE",
                role_label="FOTO_ENTREGA_RECIBIDA_ORIGINAL",
                case_id=case_id,
                target_filename=f"{dc['code'].lower()}_orig.jpg",
            )

        if dc["ref_img"] and dc["ref_img"].exists():
            register_local_media(
                conn,
                src_path=dc["ref_img"],
                media_kind="REFERENCE_CATALOG",
                role_label="CATALOGO_REFERENCIA_FUENTE_C",
                case_id=case_id,
                target_filename=f"{dc['code'].lower()}_ref.jpg",
            )

        if dc["ill_img"] and dc["ill_img"].exists():
            register_local_media(
                conn,
                src_path=dc["ill_img"],
                media_kind="AI_ILLUSTRATIVE",
                role_label="ESCENA_CORREGIDA_CON_IA",
                case_id=case_id,
                target_filename=f"{dc['code'].lower()}_ai_corrected.png",
            )

        if dc["pre_reviewed"]:
            conn.execute(
                """
                INSERT INTO analysis_runs (
                    id, case_id, run_version, provider_type, model_name, prompt_feedback_context,
                    resulting_status, confidence_score, visual_factors_json, detections_json,
                    unverified_elements_json, discrepancy_explanation, recommended_action, duration_ms, created_at
                ) VALUES (?, ?, 1, 'MOCK_ENGINE_IDENTIFIED', 'Mock-Heuristic-Signal-v1', '',
                    'Pendiente de revisión', 0.68, ?, ?, '[]',
                    'Corrida inicial #1: Guadañadora visible (95%) e Hidrolavadora en sombra al fondo derecho (64%).',
                    'Confirmar equipo en sombra.', 165, ?)
                """,
                (
                    f"run_{uuid.uuid4().hex[:10]}",
                    case_id,
                    json.dumps({"image_quality": "MEDIA", "occlusion_status": "SOMBRA_PARCIAL", "absence_assumed": False}),
                    json.dumps(
                        [
                            {"label": "GUADAÑADORA", "matched_expected_asset": "GUADAÑADORA", "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.95, "bbox": [132, 182, 940, 880], "note": "Visible"},
                            {"label": "HIDROLAVADORA", "matched_expected_asset": "HIDROLAVADORA", "visibility": "PARTIAL", "observed_count": 1, "confidence": 0.64, "bbox": [362, 842, 648, 942], "note": "En sombra"},
                        ]
                    ),
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO reviewer_feedback (
                    id, case_id, linked_run_version, author_name, feedback_category,
                    comment_text, decision_status_override, requested_new_evidence, triggered_reanalysis, created_at
                ) VALUES (?, ?, 1, 'Coordinadora Liceth', 'DECISION_CIERRE',
                    'Se hace zoom al fondo derecho y se confirma carcasa y ruedas de la hidrolavadora junto a la guadañadora.',
                    'Revisado', 0, 1, ?)
                """,
                (f"fb_{uuid.uuid4().hex[:10]}", case_id, now),
            )
            conn.execute(
                """
                INSERT INTO analysis_runs (
                    id, case_id, run_version, provider_type, model_name, prompt_feedback_context,
                    resulting_status, confidence_score, visual_factors_json, detections_json,
                    unverified_elements_json, discrepancy_explanation, recommended_action, duration_ms, created_at
                ) VALUES (?, ?, 2, 'MOCK_ENGINE_IDENTIFIED', 'Mock-Heuristic-Signal-v1',
                    '1. Coordinadora Liceth: Se confirma hidrolavadora al fondo derecho...',
                    'Revisado', 0.96, ?, ?, '[]',
                    'Corrida #2 con feedback incorporado: Ambos activos validados y caso cerrado como Revisado.',
                    'Cierre documental conforme.', 140, ?)
                """,
                (
                    f"run_{uuid.uuid4().hex[:10]}",
                    case_id,
                    json.dumps({
                        "image_quality": "ALTA",
                        "occlusion_status": "SIN_OCLUSION",
                        "absence_assumed": False,
                        "coherence_audit": build_coherence_audit(
                            case_row={"reported_free_text": dc["reported"]},
                            expected_assets=[{"raw_asset_name": a[0]} for a in dc["assets"]],
                            resulting_status="Revisado",
                            discrepancy_explanation="Ambos activos validados y caso cerrado como Revisado.",
                        ),
                    }),
                    json.dumps(
                        [
                            {"label": "GUADAÑADORA", "matched_expected_asset": "GUADAÑADORA", "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.95, "bbox": [132, 182, 940, 880], "note": "Validada"},
                            {"label": "HIDROLAVADORA", "matched_expected_asset": "HIDROLAVADORA", "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.94, "bbox": [362, 842, 648, 942], "note": "Validada por revisor"},
                        ]
                    ),
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO processing_tasks (
                    id, case_id, mode, queue_status, priority, retry_count,
                    current_stage, stage_progress_pct, queued_at, started_at, finished_at
                ) VALUES (?, ?, 'DEMO', 'PROCESSED', 5, 1, 'Resultado', 100, ?, ?, ?)
                """,
                (f"tsk_{uuid.uuid4().hex[:10]}", case_id, now, now, now),
            )
        else:
            conn.execute(
                """
                INSERT INTO processing_tasks (
                    id, case_id, mode, queue_status, priority, retry_count,
                    current_stage, stage_progress_pct, queued_at
                ) VALUES (?, ?, 'DEMO', 'PENDING', 5, 0, 'Cruce de datos', 45, ?)
                """,
                (f"tsk_{uuid.uuid4().hex[:10]}", case_id, now),
            )

        created_count += 1

    log_audit(
        conn,
        mode="DEMO",
        stage="Ingesta",
        event_type="DEMO_DISCREPANCIES_SEEDED",
        message=f"Cargados {created_count} casos Demo (8 discrepancias de activos/cajas/conteo con sus escenas corregidas por IA + 2 controles).",
    )
    return {"mode": "DEMO", "seeded_cases": created_count}
