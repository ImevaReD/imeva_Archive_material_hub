# [CLAUDE FIX C] Import riordinati. Tolti quelli mai usati nel codice: sys, plotly (subplots, graph_objects),
# openpyxl.load_workbook, smtplib, email.mime (MIMEText, MIMEMultipart), requests.
# Portati qui (prima importati dentro le funzioni o ripetuti nei blocchi): re, html, urllib.parse, json.
import os
import re
import html
import json
import time
from urllib.parse import unquote, urlsplit

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import streamlit as st
from supabase import create_client
from sqlalchemy import text

from materialconvert_functions_5 import convert_curve, average_curves

#########################################################################################################################################################
##############################################  PASSWORD ################################################################################################

if "password_entered" not in st.session_state:
    st.session_state["password_entered"] = False

def check_password():
    def password_entered():
        if st.session_state["password_input"] == st.secrets["APP_PASSWORD"]:
            st.session_state["password_correct"] = True
            del st.session_state["password_input"]
        else:
            st.session_state["password_correct"] = False

    if "password_correct" not in st.session_state:
        st.image("imeva_logo.jpg", width=200)
        st.text_input("Enter password to access IMEVA Material Hub:", type="password", on_change=password_entered, key="password_input")
        return False
    elif not st.session_state["password_correct"]:
        st.image("imeva_logo.jpg", width=200)
        st.text_input("Enter password to access IMEVA Material Hub:", type="password", on_change=password_entered, key="password_input")
        st.error("Incorrect password")
        return False
    else:
        return True

if not check_password():
    st.stop()

#########################################################################################################################################################

# [CLAUDE FIX C2] -------------------------------------------------------------------------------------------------
# Azioni sul coil usate in DUE punti del Production Hub: la finestra "Manage & Split Coil Batch" (aperta dal
# Warehouse Coil Situation) e la sezione "Actions & Edits" sotto la Production Batch Queue.
# Prima il codice di Split, Edit e Move to R&D era scritto due volte, con piccole differenze: ogni correzione
# andava ripetuta in entrambi i punti (è successo con A3 e B9). Ora c'è una sola versione per ciascuna azione.
# key_prefix distingue i widget dei due punti ("modal_" = finestra, "" = sezione Actions): chiavi uguali a prima.
# Differenze uniformate (prendendo in entrambi i punti la versione migliore):
#   - Split: "Available to split" in riquadro blu; eventuale blocco A3 dal database mostrato come errore (prima la
#     sezione Actions non lo intercettava); campi dei componenti svuotati dopo lo split (prima solo in Actions).
#   - Edit: anche la finestra permette di caricare il certificato e avvisa se l'upload fallisce (prima solo Actions).
# Delete resta diverso nei due punti: nella sezione Actions con conferma "Are you sure?" (la conferma richiede un
# riavvio della pagina, che dentro la finestra la chiuderebbe).

# [CLAUDE FIX B7] -------------------------------------------------------------------------------------------------
# SFRIDO DI TAGLIO dello split (decisione utente 30/11/2026, opzione b): la larghezza del padre non assegnata ai
# componenti è sfrido. Prima spariva senza traccia (il padre veniva azzerato). Ora:
#   - prima di confermare si vede "Sfrido: X mm ≈ Y kg" (avviso giallo oltre SPLIT_SCRAP_WARN_MM);
#   - lo sfrido viene scritto nelle note (rd_notes) del padre e dei componenti ("Notes / Log History" in R&D);
#   - dopo lo split il riepilogo compare in cima al Production Hub.
SPLIT_SCRAP_WARN_MM = 20.0   # oltre questa larghezza di sfrido [mm] il riepilogo diventa un avviso

def _split_scrap(parent_width_mm, parent_weight_kg, children_widths_mm):
    """Sfrido dello split: (larghezza [mm], peso [kg]) = residuo del padre non assegnato ai componenti."""
    scrap_mm = max(float(parent_width_mm) - sum(float(w) for w in children_widths_mm), 0.0)
    kg_per_mm = float(parent_weight_kg) / float(parent_width_mm) if parent_width_mm else 0.0
    return scrap_mm, scrap_mm * kg_per_mm
# [END CLAUDE FIX B7] ---------------------------------------------------------------------------------------------

def _render_split_form(selected_row, db_id, key_prefix=""):
    """Form "Split Coil (Father -> Sons)": divide il coil in coil più stretti e li porta in R&D."""
    kp = key_prefix
    rem_w_val = selected_row.get("rd_remaining_weight_kg")
    current_w_kg = float(rem_w_val) if pd.notna(rem_w_val) else float(selected_row.get("coil_weight_kg", 0.0))
    current_w_tons = current_w_kg / 1000.0

    rem_l_val = selected_row.get("rd_remaining_length_mm")
    current_l = float(rem_l_val) if pd.notna(rem_l_val) else float(selected_row.get("coil_length_mm", 0.0))

    # [CLAUDE FIX C2] codice base dei componenti: Component Code se compilato, altrimenti Lotto Father.
    # Prima un Component Code vuoto ("" salvato dal form Edit) dava componenti "-A", "-B"...
    _cc = str(selected_row.get('lotto_figlio') or "").strip() if pd.notna(selected_row.get('lotto_figlio')) else ""
    _lf = str(selected_row.get('lotto_number') or "").strip() if pd.notna(selected_row.get('lotto_number')) else ""
    base_lotto = _cc or _lf

    st.info(f"Available to split: **{current_w_tons:.2f} TON** / Width **{current_l:.2f} mm**")   # [CLAUDE FIX W1]; [CLAUDE FIX UI12] peso con 2 decimali (prima 3)
    # [CLAUDE FIX A3] split consentito solo per coil verificati
    split_ok, split_msg = _rd_gate(selected_row.get("quality_status"))
    if not split_ok:
        st.warning(split_msg)

    num_children = st.number_input("Number of Components", min_value=2, max_value=10, value=2, step=1, key=f"{kp}num_child_{db_id}")

    # [CLAUDE FIX B7] Prima i campi erano dentro un form: pesi dei componenti e sfrido si aggiornavano solo dopo la
    # conferma (a video restava "0.000 TON"). Ora sono in un riquadro normale: si aggiornano a ogni modifica.
    with st.container(border=True):
        children_inputs = []
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        weight_per_mm_kg = current_w_kg / current_l if current_l > 0 else 0.0   # [CLAUDE FIX W1] peso per mm di LARGHEZZA

        for i in range(int(num_children)):
            st.markdown(f"**Component {i+1} ({letters[i]})**")
            cc1, cc2, cc3 = st.columns(3)
            with cc1:
                c_lotto = st.text_input(f"Component Code {i+1}", value=f"{base_lotto}-{letters[i]}", key=f"{kp}split_lotto_{db_id}_{i}")
            with cc2:
                c_length = st.number_input(f"Width {i+1} [mm]", min_value=0.0, max_value=current_l, value=0.0, key=f"{kp}split_l_{db_id}_{i}")
            with cc3:
                c_weight_kg = c_length * weight_per_mm_kg
                c_weight_tons = c_weight_kg / 1000.0
                st.write(f"Weight {i+1} [TON]")
                st.metric(label="Peso", value=f"{c_weight_tons:.2f} TON", label_visibility="collapsed")   # [CLAUDE FIX C] etichetta vuota non più ammessa; [CLAUDE FIX UI12] 2 decimali (prima 3)

            children_inputs.append({"lotto": c_lotto, "weight": c_weight_kg, "length": c_length})
            st.write("---")

        # [CLAUDE FIX B7] riepilogo larghezze e sfrido prima della conferma
        total_l = sum(c["length"] for c in children_inputs)
        scrap_mm, scrap_kg = _split_scrap(current_l, current_w_kg, [c["length"] for c in children_inputs])
        scrap_txt = (f"Componenti: **{total_l:.1f} mm** su {current_l:.1f} mm → "
                     f"Sfrido: **{scrap_mm:.1f} mm ≈ {scrap_kg:.0f} kg**")
        if total_l <= 0:
            st.info("Inserisci le larghezze dei componenti: lo sfrido viene calcolato automaticamente.")
        elif total_l > current_l:
            st.error(f"Componenti: {total_l:.1f} mm — superano la larghezza del coil ({current_l:.1f} mm).")
        elif scrap_mm > SPLIT_SCRAP_WARN_MM:
            st.warning(f"⚠️ {scrap_txt} (oltre {SPLIT_SCRAP_WARN_MM:.0f} mm: controlla le larghezze)")
        else:
            st.info(scrap_txt)

        if st.button("Confirm Split & Close Parent", key=f"{kp}split_confirm_{db_id}", width="stretch", disabled=not split_ok):   # [CLAUDE FIX A3]
            if total_l > current_l:
                st.error("Sum of child widths exceeds parent coil width!")   # [CLAUDE FIX W1]
            elif any(c["length"] <= 0 for c in children_inputs):
                # [CLAUDE FIX B7] prima si potevano confermare componenti larghi 0 mm (tutto il coil finiva in sfrido)
                st.error("Ogni componente deve avere una larghezza maggiore di 0 mm.")
            else:
                try:   # [CLAUDE FIX A3] eventuale blocco dal controllo lato database
                    split_cloud_material(db_id, children_inputs, auto_promote_rd=True)
                except ValueError as gate_err:
                    st.error(str(gate_err))
                else:
                    for idx in range(int(num_children)):   # svuota i campi dei componenti
                        st.session_state.pop(f"{kp}split_l_{db_id}_{idx}", None)
                        st.session_state.pop(f"{kp}split_lotto_{db_id}_{idx}", None)
                    # [CLAUDE FIX B7] riepilogo mostrato in cima al Production Hub dopo il riavvio della pagina
                    st.session_state["split_last_msg"] = (
                        f"✂️ Split di **{base_lotto or 'coil'}** in {len(children_inputs)} componenti "
                        f"({', '.join(c['lotto'] for c in children_inputs)}), portati in R&D. "
                        f"Sfrido: **{scrap_mm:.1f} mm ≈ {scrap_kg:.0f} kg** (scritto nelle note del coil).")
                    st.cache_data.clear()
                    st.rerun()

def _render_edit_form(selected_row, db_id, key_prefix=""):
    """Form "Edit Selected Batch Values": modifica i dati del coil e (facoltativo) carica il certificato."""
    kp = key_prefix
    with st.form(key=f"{kp}edit_form_{db_id}"):
        new_grade = _grade_select("Grade", current=selected_row.get("grade", ""), key=f"{kp}edit_grade_{db_id}")   # [CLAUDE FIX GR1]
        # [CLAUDE FIX B3] valori iniziali letti con _safe_num(): un campo vuoto (NULL) non viene più riscritto come NaN
        new_thickness = st.number_input("Thickness [mm]", value=_safe_num(selected_row.get("thickness")), step=0.1)
        new_yield = st.number_input("Yield Stress [MPa]", value=_safe_num(selected_row.get("yield_mpa")), step=5.0)
        new_uts = st.number_input("Failure Stress [MPa]", value=_safe_num(selected_row.get("uts_mpa")), step=5.0)
        new_elong = st.number_input("Elongation [%]", value=_safe_num(selected_row.get("elongation_pct")), step=0.5)

        db_weight_kg = _safe_num(selected_row.get("coil_weight_kg"))   # [CLAUDE FIX B3] valore sicuro (NULL -> 0)
        initial_weight_tons = db_weight_kg / 1000.0 if db_weight_kg else 0.0
        new_weight_tons = st.number_input("Coil Weight [TON]", value=initial_weight_tons, step=1.0, format="%.2f")   # [CLAUDE FIX UI12] peso con 2 decimali (prima %.3f)
        # [CLAUDE FIX W1] coil_length_mm = LARGHEZZA coil: prima "Coil Length [mm]"
        new_length = st.number_input("Coil Width [mm]", value=_safe_num(selected_row.get("coil_length_mm")), step=10.0)

        val_padre = selected_row.get("lotto_number", "") if pd.notna(selected_row.get("lotto_number")) else ""
        val_figlio = selected_row.get("lotto_figlio", "") if pd.notna(selected_row.get("lotto_figlio")) else ""

        new_lotto_padre = st.text_input("Lotto Father", value=str(val_padre))
        new_component_code = st.text_input("Component Code", value=str(val_figlio))
        new_provider = st.text_input("Provider", value=str(selected_row.get("provider", "")))
        new_certificate = st.file_uploader(
            "Upload Material Certificate (PDF / Image)",
            type=["pdf", "png", "jpg", "jpeg"],
            key=f"{kp}cert_file_{db_id}"
        )

        submitted_edit = st.form_submit_button("💾 Save Changes", width="stretch")
        if submitted_edit and not new_grade:
            # [CLAUDE FIX GR1] "Altro" scelto senza scrivere il nome: non si salva un grade vuoto
            st.error(f"Grade mancante: scegli un acciaio dall'elenco oppure scrivi il nome nel campo '{GRADE_OTHER}'.")
        elif submitted_edit:
            # [CLAUDE FIX C1] Prima compariva "Batch updated successfully!" anche se l'upload falliva,
            # e lo st.rerun() cancellava subito il messaggio di errore. Ora si controlla l'esito.
            cert_ok = update_cloud_material(
                db_id,
                grade=new_grade, thickness=new_thickness,
                yield_mpa=new_yield, uts_mpa=new_uts,
                elongation_pct=new_elong, lotto_number=new_lotto_padre,
                lotto_figlio=new_component_code, provider=new_provider,
                coil_weight_kg=new_weight_tons * 1000.0, coil_length_mm=new_length,
                uploaded_file=new_certificate
            )
            st.cache_data.clear()
            if cert_ok:
                st.success("Batch updated successfully!")
                st.rerun()
            else:
                st.warning("⚠️ Valori del coil salvati, ma il certificato NON è stato caricato (vedi errore sopra).")

def _render_move_to_rd_button(selected_row, db_id, key_prefix=""):
    """Pulsante "Move to R&D" (solo coil verificati, regola A3)."""
    # [CLAUDE FIX A3] "Move to R&D" solo per coil verificati
    move_ok, move_msg = _rd_gate(selected_row.get("quality_status"))
    if st.button(" Move to R&D", key=f"{key_prefix}rnd_{db_id}", width="stretch", disabled=not move_ok):
        try:
            promote_cloud_material(db_id)
        except ValueError as gate_err:
            st.error(str(gate_err))
        else:
            st.success("Moved to R&D!")
            st.cache_data.clear()
            st.rerun()
    if not move_ok:
        st.caption(move_msg)
# [END CLAUDE FIX C2] ---------------------------------------------------------------------------------------------

@st.dialog(" Manage & Split Coil Batch", width="large")
def open_coil_management_dialog(grade, thick, length, group_rows):
    st.write(f"### 📦 Selected Group: **{grade} | {thick} mm | W {length:.0f} mm**")   # [CLAUDE FIX W1] W = larghezza
    st.markdown("Select a specific coil/lotto from this group to manage or split:")
    
    coil_options = {}
    for _, row in group_rows.iterrows():
        db_id = int(row['id'])
        seq_id = db_id   # [CLAUDE FIX B8] ID # = numero del coil nel database (colonna id): fisso, uguale in tutta l'app (prima: posizione nell'elenco, cambiava)
        
        father = row.get('lotto_number', '')
        son = row.get('lotto_figlio', '')
        lotto_str = f"{father} → {son}" if (father and son) else (son or father or "No Lotto")
        
        label = f"Queue ID #{seq_id} | Lotto: {lotto_str}"
        coil_options[label] = db_id

    selected_coil_label = st.selectbox("Choose Specific Coil", options=list(coil_options.keys()))
    selected_db_id = coil_options[selected_coil_label]
    
    # Get the specific row data
    selected_row = group_rows[group_rows['id'].astype(int) == int(selected_db_id)].iloc[0]
    
    st.write("---")
    tabs = st.tabs([" Split Coil", "✏️ Edit Values", "🗑 Delete / Move"])
    
    with tabs[0]:
        st.markdown(" Split Coil (Father -> Sons)")
        _render_split_form(selected_row, selected_db_id, key_prefix="modal_")   # [CLAUDE FIX C2] codice comune

    with tabs[1]:
        st.markdown(" ✏️ Edit Selected Batch Values")
        _render_edit_form(selected_row, selected_db_id, key_prefix="modal_")   # [CLAUDE FIX C2] codice comune

    with tabs[2]:
        st.markdown("#### 🗑 Delete or Move Batch")
        col_m1, col_m2 = st.columns(2)
        with col_m1:
            _render_move_to_rd_button(selected_row, selected_db_id, key_prefix="modal_")   # [CLAUDE FIX C2] codice comune
        with col_m2:
            # [CLAUDE FIX DEL1] Prima "Delete Batch" nella finestra eliminava il coil subito, senza conferma.
            # Ora il pulsante si attiva solo dopo aver spuntato la casella di conferma (la conferma "Are you sure?"
            # della sezione Actions non si può usare qui: il riavvio della pagina chiuderebbe la finestra).
            del_confirm = st.checkbox("Confermo l'eliminazione", key=f"modal_del_confirm_{selected_db_id}")
            if st.button("🗑 Delete Batch", key=f"modal_del_{selected_db_id}", width="stretch", disabled=not del_confirm):
                delete_cloud_material(selected_db_id)
                st.success("Batch deleted!")
                st.cache_data.clear()
                st.rerun()

#########################################################################################################################################################


#########################################################################################################################################################
##############################################  PAGE CONFIGURATION & DATABASE SETUP #####################################################################

st.set_page_config(page_title="IMEVA Materials Hub", layout="wide")

# [CLAUDE FIX C3] ------------------------------------------------------------------------------------------------
# SUPABASE_URL deve essere l'indirizzo BASE del progetto: https://<progetto>.supabase.co
# Se nel secrets.toml viene incollato l'URL della Data API (".../rest/v1/") le chiamate allo Storage finiscono
# su un indirizzo sbagliato (.../rest/v1/storage/v1/...). Qui l'URL viene normalizzato togliendo il suffisso.
def _supabase_base_url():
    raw = str(st.secrets["connections"]["supabase"]["SUPABASE_URL"]).strip().rstrip("/")
    for suffix in ("/rest/v1", "/storage/v1", "/auth/v1"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
    return raw
# [END CLAUDE FIX C3] --------------------------------------------------------------------------------------------

@st.cache_resource
def init_supabase_client():
    url = _supabase_base_url()   # [CLAUDE FIX C3] prima: SUPABASE_URL usato così com'era
    key = st.secrets["connections"]["supabase"]["SUPABASE_KEY"]
    return create_client(url, key)

supabase_client = init_supabase_client()

# [CLAUDE FIX C1] -------------------------------------------------------------------------------------------------
# PROBLEMA: upload certificati -> errore 403 "Invalid Compact JWS".
# Causa: SUPABASE_KEY è una chiave del nuovo formato "sb_secret_..." (non è un JWT). La libreria supabase-py la invia
# anche nell'header "Authorization: Bearer ...", e lo Storage di Supabase prova a verificarla come JWT -> rifiuto.
# La documentazione Supabase indica di inviare le chiavi publishable/secret SOLO nell'header "apikey".
# SOLUZIONE: client Storage dedicato che invia la chiave solo nell'header "apikey" quando la chiave è "sb_...".
# Con le chiavi legacy (JWT "eyJ...") si continua a usare il client standard, come prima.
# [CLAUDE FIX C2] -------------------------------------------------------------------------------------------------
# Sostituisce la soluzione C1b (che disattivava lo Storage con le chiavi "sb_..."): le chiavi JWT legacy saranno
# ritirate da Supabase a inizio 2027, quindi l'app deve funzionare con le chiavi nuove "sb_secret_...".
# Funzionamento delle chiavi nuove (documentazione API gateway Supabase): la chiave va inviata SOLO nell'header
# "apikey"; il gateway riconosce la chiave del progetto e la sostituisce con un token JWT interno valido per lo Storage.
# Diagnosi errori visti:
#   - 403 "Invalid Compact JWS"                          -> chiave inviata anche come Authorization: Bearer (C1)
#   - 400 "headers must have required property 'authorization'" -> il gateway NON ha riconosciuto la chiave:
#       chiave non valida per questo progetto (revocata, di un altro progetto o copiata incompleta).
# Configurazione (.streamlit/secrets.toml, sezione [connections.supabase]):
#   - SUPABASE_STORAGE_KEY (opzionale) = chiave usata solo per lo Storage; se assente si usa SUPABASE_KEY
#   - chiave "sb_..."  -> client Storage con solo header "apikey"
#   - chiave "eyJ..." (legacy, finché disponibile) -> client standard (Authorization: Bearer)
STORAGE_KEY_MISSING_MSG = (
    "Upload certificati non disponibile: nessuna chiave Supabase configurata per lo Storage "
    "(SUPABASE_STORAGE_KEY o SUPABASE_KEY in .streamlit/secrets.toml)."
)

@st.cache_resource
def init_storage_client():
    sb_conf = st.secrets["connections"]["supabase"]
    url = _supabase_base_url()   # [CLAUDE FIX C3] URL base normalizzato
    key = str(sb_conf.get("SUPABASE_STORAGE_KEY") or sb_conf.get("SUPABASE_KEY") or "").strip()
    if not key:
        return None
    if key.startswith("sb_"):
        from storage3 import SyncStorageClient
        return SyncStorageClient(f"{url}/storage/v1/", headers={"apikey": key})
    if key == str(sb_conf.get("SUPABASE_KEY") or "").strip():
        return supabase_client.storage
    return create_client(url, key).storage

storage_client = init_storage_client()


def _storage_error_hint(err):
    """[CLAUDE FIX C2] Traduce gli errori di autenticazione dello Storage in un'indicazione pratica."""
    msg = str(err)
    if "property 'authorization'" in msg or "Invalid Compact JWS" in msg:
        return (" → La chiave Supabase non è stata riconosciuta dal progetto. In Supabase: Settings → API Keys → "
                "'Secret keys': crea/visualizza la chiave sb_secret_..., copiala PER INTERO e incollala in "
                ".streamlit/secrets.toml come SUPABASE_KEY (o SUPABASE_STORAGE_KEY). Controlla anche che "
                "SUPABASE_URL sia quello dello stesso progetto. Poi riavvia l'app.")
    if "Bucket not found" in msg:
        return " → In Supabase: Storage → crea il bucket 'certificate_storage' (pubblico)."
    return ""
# [END CLAUDE FIX C2] ---------------------------------------------------------------------------------------------


def _safe_storage_name(name):
    """[CLAUDE FIX C1] Nome file sicuro per lo Storage: spazi e caratteri speciali sostituiti con '_'."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(name))
# [END CLAUDE FIX C1] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX C] Tolto "st.cache_data.clear()" eseguito a ogni interazione: l'app non usa @st.cache_data
# (tutte le query hanno ttl=0, cioè vengono sempre rilette dal database), quindi non aveva alcun effetto.
try:
    conn = st.connection("supabase", type="sql")
except Exception as e:
    st.error(f"IMEVA MATERIAL HUB ERROR: Failed to connect to Supabase Cloud Database: {e}")
    st.stop()

# [CLAUDE FIX A6] -------------------------------------------------------------------------------------------------
# Nuove colonne per salvare le 3 prove di trazione della "Quality Verification Hub" (prima veniva salvato solo lo stato).
#   lab_tensile_json   -> JSON con le 3 prove (yield / uts / allungamento), medie, riferimenti, tolleranze ed esito
#   lab_yield_avg_mpa  -> media snervamento [MPa]      lab_uts_avg_mpa -> media resistenza [MPa]
#   lab_elong_avg_pct  -> media allungamento [%]       lab_test_date   -> data/ora della verifica
# Le colonne vengono create automaticamente (una sola volta per avvio) se non esistono: ADD COLUMN IF NOT EXISTS
# non modifica né cancella dati esistenti. Le stesse istruzioni sono in schema.sql.
@st.cache_resource
def ensure_lab_tensile_columns():
    with conn.session as s:
        s.execute(text("""
            ALTER TABLE materials
                ADD COLUMN IF NOT EXISTS lab_tensile_json JSONB,
                ADD COLUMN IF NOT EXISTS lab_yield_avg_mpa NUMERIC,
                ADD COLUMN IF NOT EXISTS lab_uts_avg_mpa NUMERIC,
                ADD COLUMN IF NOT EXISTS lab_elong_avg_pct NUMERIC,
                ADD COLUMN IF NOT EXISTS lab_test_date TIMESTAMPTZ;
        """))
        s.commit()
    return True

try:
    ensure_lab_tensile_columns()
except Exception as e:
    st.error(f"IMEVA MATERIAL HUB ERROR: impossibile creare le colonne delle prove di trazione (eseguire schema.sql): {e}")
    st.stop()


def _lab_tests_from_json(raw):
    """[CLAUDE FIX A6] Converte lab_tensile_json (dict o testo JSON) in dict; {} se vuoto o non valido."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}
# [END CLAUDE FIX A6] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX B13] -------------------------------------------------------------------------------------------------
# Conversione dei dati salvati nel database (curve dog-bone e analisi chimica) nel formato usato dall'R&D Deck.
# Usate per rileggere i dati dal database a ogni apertura dell'R&D Deck (prima venivano letti solo all'avvio della
# sessione: i dati caricati da un altro utente comparivano solo dopo il riavvio dell'app).
def _json_obj(raw):
    """dict da JSON (testo o dict); None se vuoto o non valido."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    if isinstance(raw, dict):
        return raw
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None

def _curves_from_json(raw):
    """Curve dog-bone salvate -> dizionario per st.session_state.experimental_curves (None se assenti)."""
    d = _json_obj(raw)
    if not d:
        return None
    arr = lambda k: np.array(d.get(k) or [])
    return {
        "strain": arr("strain"), "stress_MPa": arr("stress_MPa"),
        "sigy_MPa": _safe_num(d.get("sigy_MPa")), "uts_MPa": _safe_num(d.get("uts_MPa")),
        "E_GPa": _safe_num(d.get("E_GPa")), "elongation_pct": _safe_num(d.get("elongation_pct")),
        "avg_strain": arr("avg_strain"), "avg_stress": arr("avg_stress"),
        "eng_strain_clean": arr("eng_strain_clean"), "eng_stress_clean": arr("eng_stress_clean"),
        "deck": d.get("deck") or "",
    }

def _chem_from_json(raw):
    """Analisi spettrometro salvata -> {"df": DataFrame, "comp": dict} (None se assente)."""
    d = _json_obj(raw)
    if not d or not (d.get("df_records") or d.get("comp")):
        return None
    # [CLAUDE FIX B14b] Il database (JSONB) riordina le chiavi in ordine alfabetico: senza correzione la tabella
    # riletta mostrava Al, As, B, C… con "Elements" in fondo. Ora:
    #   - nomi colonna normalizzati ("C   (%)" -> "C (%)"), anche per le analisi salvate prima di questa correzione;
    #   - ordine originale ripristinato dalla lista "columns" salvata con l'analisi; per le analisi vecchie (senza
    #     "columns") almeno "Elements" viene rimessa in prima posizione.
    df = pd.DataFrame(d.get("df_records") or [])
    df.columns = [_spec_col_name(c) for c in df.columns]
    order = [_spec_col_name(c) for c in (d.get("columns") or [])]
    if order:
        df = df[[c for c in order if c in df.columns] + [c for c in df.columns if c not in order]]
    elif "Elements" in df.columns:
        df = df[["Elements"] + [c for c in df.columns if c != "Elements"]]
    comp = {_spec_col_name(k): v for k, v in (d.get("comp") or {}).items()}
    if order:
        comp = {k: comp[k] for k in order if k in comp} | {k: v for k, v in comp.items() if k not in order}
    return {"df": df, "comp": comp}
# [END CLAUDE FIX B13] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX B14b] ------------------------------------------------------------------------------------------------
# Lo spettrometro (es. Sirio Analitix) scrive i nomi colonna con più spazi ("C   (%)", "Si  (%)"): nel grafico le
# etichette risultavano con spazi in coda. Gli spazi multipli vengono ridotti a uno solo ("C (%)").
def _spec_col_name(col):
    """Nome colonna del report spettrometro senza spazi multipli."""
    return " ".join(str(col).split())
# [END CLAUDE FIX B14b] --------------------------------------------------------------------------------------------

def upload_certificate_to_cloud(uploaded_file, lotto_identifier):
    """Uploads a certificate file to the Supabase 'certificate_storage' bucket and returns its public URL."""
    if storage_client is None:   # [CLAUDE FIX C1b/C2] nessuna chiave Storage configurata
        st.error(STORAGE_KEY_MISSING_MSG)
        return None
    try:
        file_ext = uploaded_file.name.split('.')[-1]
        file_path = f"certs/{_safe_storage_name(lotto_identifier)}_{int(time.time())}.{file_ext}"   # [CLAUDE FIX C1] nome sicuro
        
        # Push bytes to Supabase Storage
        # [CLAUDE FIX C1] storage_client al posto di supabase_client.storage (vedi init_storage_client)
        storage_client.from_("certificate_storage").upload(
            path=file_path,
            file=uploaded_file.getvalue(),
            file_options={"content-type": uploaded_file.type, "upsert": "true"}
        )
        
        # Retrieve public URL
        public_url = storage_client.from_("certificate_storage").get_public_url(file_path)   # [CLAUDE FIX C1]
        return public_url
    except Exception as e:
        st.error(f"Cloud Storage Upload Error: {e}{_storage_error_hint(e)}")   # [CLAUDE FIX C2] + suggerimento
        return None

# [CLAUDE FIX D3] -------------------------------------------------------------------------------------------------
# Certificati in bucket PRIVATO (decisione utente, sicurezza punto D - opzione B).
# Prima il bucket "certificate_storage" era pubblico: chiunque avesse l'indirizzo del PDF poteva aprirlo, senza
# password e per sempre. Ora "View Cert" genera ogni volta un LINK TEMPORANEO (signed URL) che scade dopo
# CERT_LINK_EXPIRES_S secondi. Il caricamento dei certificati non cambia (usa la chiave secret).
# Nel database resta salvato l'indirizzo "pubblico" come prima: da quello si ricava il percorso del file nel bucket,
# quindi i certificati già caricati funzionano senza ricaricarli e senza modificare il database.
CERT_BUCKET = "certificate_storage"
CERT_LINK_EXPIRES_S = 3600   # durata del link temporaneo: 1 ora

def _cert_object_path(stored_value):
    """Percorso del file nel bucket (es. 'certs/37_cert.pdf') ricavato dall'indirizzo salvato nel database."""
    s = str(stored_value or "").strip()
    if not s:
        return None
    path = unquote(urlsplit(s).path) if s.lower().startswith("http") else s
    marker = f"/{CERT_BUCKET}/"
    if marker in path:
        path = path.split(marker, 1)[1]
    return path.lstrip("/") or None

def _signed_cert_url(stored_value):
    """Restituisce (link_temporaneo, errore). link_temporaneo è None se non è stato possibile crearlo."""
    if storage_client is None:
        return None, STORAGE_KEY_MISSING_MSG
    obj_path = _cert_object_path(stored_value)
    if not obj_path:
        return None, "Percorso del certificato non valido."
    try:
        res = storage_client.from_(CERT_BUCKET).create_signed_url(obj_path, CERT_LINK_EXPIRES_S)
        url = (res.get("signedURL") or res.get("signedUrl")) if isinstance(res, dict) else res
        return (url, None) if url else (None, f"File non trovato nello Storage: {obj_path}")
    except Exception as e:
        return None, f"Impossibile creare il link al certificato ({obj_path}): {e}{_storage_error_hint(e)}"
# [END CLAUDE FIX D3] ---------------------------------------------------------------------------------------------

@st.dialog("Supplier Mill Certificate Viewer", width="large")
def show_cert_modal(mat_name, cert_url, info):
    st.markdown(f"### Material: `{mat_name}`")
    st.write(f"**Grade:** {info.get('grade')} | **Lotto:** {info.get('lotto_number')} | **Provider:** {info.get('provider')}")
    st.divider()
    
    if cert_url:
        # [CLAUDE FIX D3] link temporaneo al posto dell'indirizzo pubblico permanente
        signed_url, sign_err = _signed_cert_url(cert_url)
        if not signed_url:
            st.error(sign_err)
            return
        st.markdown(f" [Open certificate in a new browser tab]({signed_url})", unsafe_allow_html=True)
        st.caption(f"🔒 Link temporaneo: valido {CERT_LINK_EXPIRES_S // 60} minuti. Per riaprire il certificato dopo la scadenza usa di nuovo 'View Cert'.")
        if str(_cert_object_path(cert_url) or "").lower().endswith(('.png', '.jpg', '.jpeg', '.webp')):
            st.image(signed_url, caption="Certificate Document", width="stretch")
        else:
            st.info(" Inline PDF previews are often restricted by security policies. Use the link above if the viewer below appears empty.")
            st.markdown(f'<iframe src="{signed_url}" width="100%" height="600px"></iframe>', unsafe_allow_html=True)
    else:
        st.warning("No certificate URL provided.")


if "chemical_reports" not in st.session_state:
    st.session_state.chemical_reports = {}

# [CLAUDE NOTE B13] caricamento iniziale mantenuto per compatibilità: l'R&D Deck ora rilegge comunque i dati dal DB
if "reports_loaded_from_cloud" not in st.session_state:
    try:
        df_cloud_reports = conn.query("SELECT id, spectrometer_data_json FROM materials WHERE spectrometer_data_json IS NOT NULL;", ttl=0)
        
        for _, row in df_cloud_reports.iterrows():
            m_id = row.get("id")
            spec_json = row.get("spectrometer_data_json")
            
            if isinstance(spec_json, str):   # [CLAUDE FIX C] json già importato in testa al file
                try:
                    spec_json = json.loads(spec_json)
                except Exception:
                    spec_json = {}
                    
            if spec_json and isinstance(spec_json, dict):
                # [CLAUDE FIX B14b] stessa conversione dell'R&D Deck (nomi colonna e ordine originale ripristinati)
                _chem_init = _chem_from_json(spec_json)
                if _chem_init and not _chem_init["df"].empty:
                    st.session_state.chemical_reports[int(m_id)] = _chem_init
        st.session_state.reports_loaded_from_cloud = True
    except Exception as e:
        pass


# [CLAUDE FIX W1] -------------------------------------------------------------------------------------------------
# NOTA MODELLO DATI: le colonne DB "coil_length_mm" e "rd_remaining_length_mm" contengono la LARGHEZZA del coil [mm]
# (non la lunghezza). I nomi delle colonne NON sono stati cambiati per non richiedere una migrazione del database
# Supabase e non perdere i dati esistenti: sono cambiate solo le etichette dell'interfaccia e i commenti.
# Lo split (slitting) divide il coil in coil di larghezza minore: peso figlio = larghezza figlio x (peso / larghezza padre).
# [END CLAUDE FIX W1] ---------------------------------------------------------------------------------------------
def fetch_cloud_materials(hub_section="PROD", family='METALS'):
    """Fetch entries filtered by hub section, including Components Warehouse (COMP), RD, and Quality Status fields."""
    
    if hub_section == "RD":
        query = """
            SELECT 
                id, parent_id, family, hub_section, grade, thickness, 
                yield_mpa, uts_mpa, elongation_pct, coil_weight_kg, coil_length_mm, 
                rd_remaining_weight_kg, rd_remaining_length_mm, rd_notes, 
                lotto_number, lotto_figlio, provider, 
                certificate_url AS datasheet, 
                is_promoted, codice, description, quantity, quality_status
            FROM materials 
            WHERE hub_section = 'RD' AND family = :fam   -- [CLAUDE FIX B9] posizione solo da hub_section
            ORDER BY id DESC;
        """
        return conn.query(query, params={"fam": family}, ttl=0)

    # [CLAUDE FIX A1] -------------------------------------------------------------------------------------------
    # Nuova sorgente dati dedicata alla pagina R&D Deck.
    # Prima l'R&D Deck usava la query PROD (default) e la query "RD" qui sopra non veniva mai chiamata.
    # Requisito: nell'R&D Deck devono essere visibili sia i coil ancora in produzione (Standby / Verified)
    # sia quelli già passati in R&D (hub_section = 'RD' oppure is_promoted = 1).
    # L'esclusione dei NON CONFORMI e la suddivisione per stato vengono fatte dal filtro "Filter by Status".
    # L'Area Components Warehouse (COMP) resta esclusa.
    elif hub_section == "RD_DECK":
        query = """
            SELECT 
                id, parent_id, family, hub_section, grade, thickness, 
                yield_mpa, uts_mpa, elongation_pct, coil_weight_kg, coil_length_mm, 
                rd_remaining_weight_kg, rd_remaining_length_mm, rd_notes, 
                lotto_number, lotto_figlio, provider, 
                certificate_url AS datasheet, 
                is_promoted, codice, description, quantity, quality_status,
                lab_yield_avg_mpa, lab_uts_avg_mpa, lab_elong_avg_pct, lab_test_date, lab_tensile_json,   -- [CLAUDE FIX A6] prove di trazione
                experimental_curves_json, spectrometer_data_json   -- [CLAUDE FIX B13] curve dog-bone e chimica lette dal DB
            FROM materials 
            WHERE (hub_section IN ('PROD', 'RD') OR hub_section IS NULL) AND family = :fam   -- [CLAUDE FIX B9] is_promoted non più usata
            ORDER BY id DESC;
        """
        return conn.query(query, params={"fam": family}, ttl=0)
    # [END CLAUDE FIX A1] ---------------------------------------------------------------------------------------
        
    elif hub_section == LOC_COMP:   # [CLAUDE FIX HOME4] prima "CRUSH"
        query = """
            SELECT 
                id, parent_id, family, hub_section, grade, 
                lotto_number, lotto_figlio, codice, description, quantity, rd_notes, quality_status
            FROM materials 
            WHERE hub_section IN ('COMP', 'CRUSH') AND family = :fam   -- [CLAUDE FIX HOME4] 'CRUSH' = vecchio valore, letto per sicurezza
            ORDER BY id DESC;
        """
        return conn.query(query, params={"fam": family}, ttl=0)
        
    else:
        query = """
            SELECT 
                id, parent_id, family, hub_section, grade, thickness, 
                yield_mpa, uts_mpa, elongation_pct, coil_weight_kg, coil_length_mm, 
                rd_remaining_weight_kg, rd_remaining_length_mm, rd_notes, 
                lotto_number, lotto_figlio, provider, 
                certificate_url AS datasheet, 
                is_promoted, codice, description, quantity, quality_status,
                lab_yield_avg_mpa, lab_uts_avg_mpa, lab_elong_avg_pct, lab_test_date, lab_tensile_json   -- [CLAUDE FIX A6] prove di trazione
            FROM materials 
            WHERE (hub_section IN ('PROD', 'RD') OR hub_section IS NULL) AND family = :fam 
            ORDER BY id DESC;
        """
        # [CLAUDE FIX B9] Prima i coil passati in R&D avevano hub_section = 'PROD' (+ is_promoted = 1) e comparivano
        # nella Production Batch Queue con "🔬 R&D". Ora hanno hub_section = 'RD': la query li include per mantenere
        # lo stesso comportamento (il Warehouse li esclude, la tabella li mostra con "🔬 R&D").
        return conn.query(query, params={"fam": family}, ttl=0)

# [CLAUDE FIX B17] -----------------------------------------------------------------------------------------------
# Controllo dei dati obbligatori di un NUOVO coil (Manual Form e import da file). Prima si poteva salvare un coil
# senza grade, spessore, peso, larghezza o valori del certificato: il coil finiva senza gruppo nel Warehouse e la
# verifica di laboratorio non poteva essere eseguita (B2). Restituisce la lista degli errori (vuota = dati validi).
def _validate_new_coil(grade, thickness, yield_mpa, uts_mpa, elongation, lotto_padre, lotto_figlio, weight_tons, width_mm):
    def _num(v):
        try:
            f = float(v)
            return None if np.isnan(f) else f
        except (TypeError, ValueError):
            return None
    def _txt(v):
        t = "" if v is None else str(v).strip()
        return "" if t.lower() in ("", "none", "nan", "unknown") else t

    errors = []
    if not _txt(grade):
        errors.append("1. Material Grade obbligatorio")
    checks = [
        (thickness, "2. Thickness [mm]"), (yield_mpa, "3. Yield Stress [MPa] (certificato)"),
        (uts_mpa, "4. Ultimate Stress [MPa] (certificato)"), (elongation, "5. Elongation [%] (certificato)"),
        (weight_tons, "9. Coil Weight [TON]"), (width_mm, "10. Coil Width [mm]"),
    ]
    for val, label in checks:
        f = _num(val)
        if f is None or f <= 0:
            errors.append(f"{label} obbligatorio e maggiore di 0")
    if not _txt(lotto_padre) and not _txt(lotto_figlio):
        errors.append("indicare almeno 6. Lotto Father o 7. Component Code")
    y, u, e = _num(yield_mpa), _num(uts_mpa), _num(elongation)
    if y and u and y > u:
        errors.append("lo snervamento (Yield) non può essere maggiore della resistenza (UTS)")
    if e and e > 100:
        errors.append("5. Elongation deve essere una percentuale (≤ 100)")
    return errors
# [END CLAUDE FIX B17] -------------------------------------------------------------------------------------------

def insert_cloud_material(
    grade, thickness, yield_mpa, uts_mpa, elongation, lotto_padre, lotto_figlio, provider, 
    family, cert_path=None, coil_weight=0.0, coil_length=0.0, coil_length_mm=None
):
    """Insert new production batch into Supabase supporting mutually exclusive Padre/Figlio lottos."""
    actual_length = coil_length_mm if coil_length_mm is not None else coil_length
    
    with conn.session as s:
        s.execute(
            text("""
                INSERT INTO materials (
                    grade, thickness, yield_mpa, uts_mpa, elongation_pct, 
                    lotto_number, lotto_figlio, provider, family, certificate_url, 
                    coil_weight_kg, coil_length_mm,
                    rd_remaining_weight_kg, rd_remaining_length_mm, quality_status,
                    hub_section, is_promoted
                )
                VALUES (
                    :grade, :thick, :ys, :uts, :elong, 
                    :l_padre, :l_figlio, :prov, :fam, :cert, 
                    :c_wt, :c_len, :c_wt, :c_len, :qstat,
                    'PROD', 0
                )
            """),
            {
                "grade": grade, "thick": thickness, "ys": yield_mpa, 
                "uts": uts_mpa, "elong": elongation, 
                "l_padre": lotto_padre if lotto_padre else None, 
                "l_figlio": lotto_figlio if lotto_figlio else None, 
                "prov": provider, "fam": family, "cert": cert_path, 
                "c_wt": coil_weight, "c_len": actual_length,
                "qstat": QS_PENDING   # [CLAUDE FIX B9] codice (prima la scritta "🟢 Standby"); posizione PROD esplicita
            }
        )
        s.commit()

# [CLAUDE FIX B9] -------------------------------------------------------------------------------------------------
# STATO QUALITÀ e POSIZIONE del coil: un'unica definizione usata da tutta l'app.
# Prima:
#   - lo stato era salvato nel database come scritta con emoji ("Verified ✅", "Conditionally Verified ✅⚠️", ...)
#     e riconosciuto cercando pezzi di testo ("Verified" nella scritta): cambiare una scritta rompeva i dati;
#   - la posizione era in due colonne (is_promoted 0/1 e hub_section) che potevano non coincidere.
# Ora:
#   - nel database lo stato è un CODICE: PENDING / VERIFIED / CONDITIONAL / REJECTED;
#   - le scritte a video (decisione utente 30/11/2026: in italiano) sono solo in QS_LABELS: si possono cambiare
#     qui senza toccare i dati;
#   - la posizione è la colonna hub_section (PROD / RD / COMP); is_promoted viene scritta sempre insieme
#     (1 = RD, 0 = altro) solo per compatibilità. Un vincolo nel database (B9_migrazione_stati.sql) le tiene allineate.
# Conversione dei dati esistenti: script una tantum B9_migrazione_stati.sql. Le funzioni qui sotto riconoscono
# comunque anche le vecchie scritte e il vecchio "is_promoted = 1": l'app funziona anche prima della conversione.
QS_PENDING = "PENDING"            # coil non ancora verificato in laboratorio
QS_VERIFIED = "VERIFIED"          # prove conformi al certificato
QS_CONDITIONAL = "CONDITIONAL"    # prove sotto il certificato ma entro la tolleranza (B1)
QS_REJECTED = "REJECTED"          # prove fuori tolleranza: non conforme
QS_LABELS = {
    QS_PENDING: "🟢 In attesa",
    QS_VERIFIED: "✅ Verificato",
    QS_CONDITIONAL: "✅⚠️ Verificato con riserva",
    QS_REJECTED: "❌ Non conforme",
}
# [CLAUDE FIX HOME4] sezione dei componenti: 'COMP' (prima 'CRUSH', vecchio nome "Area Crush"; HOME4_rinomina_sezione.sql)
LOC_PROD, LOC_RD, LOC_COMP = "PROD", "RD", "COMP"

def _qs_code(raw):
    """Stato qualità salvato (codice o vecchia scritta) -> codice QS_*. Vuoto / sconosciuto -> PENDING."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return QS_PENDING
    s = str(raw).strip()
    u = s.upper()
    if u in QS_LABELS:
        return u
    if not s or u == "NONE":
        return QS_PENDING
    # vecchie scritte (prima di B9): l'ordine dei controlli conta ("Non-Compliant" prima di "Verified")
    if "NON-COMPLIANT" in u or "REJECTED" in u or "❌" in s:
        return QS_REJECTED
    if "CONDITIONAL" in u or "⚠" in s:
        return QS_CONDITIONAL
    if "VERIFIED" in u:
        return QS_VERIFIED
    return QS_PENDING

def _qs_label(raw):
    """Scritta a video dello stato qualità."""
    return QS_LABELS[_qs_code(raw)]

def _is_in_rd(row):
    """True se il coil è in R&D (hub_section = 'RD'; per i dati non ancora convertiti anche is_promoted = 1)."""
    hub = str(row.get("hub_section") or "").strip().upper()
    if hub == LOC_RD:
        return True
    return hub in ("", LOC_PROD) and _safe_num(row.get("is_promoted")) == 1
# [END CLAUDE FIX B9] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX A3] -------------------------------------------------------------------------------------------------
# REGOLA (decisione utente): possono essere tagliati (split) o portati in R&D SOLO i coil verificati in laboratorio:
#   - VERIFIED    ("✅ Verificato")              -> prove conformi al certificato
#   - CONDITIONAL ("✅⚠️ Verificato con riserva") -> prove sotto il certificato ma entro la tolleranza
# Bloccati: coil non ancora verificati (PENDING / stato vuoto) e coil non conformi (REJECTED).
# Il controllo è fatto sia nell'interfaccia (pulsanti disattivati + messaggio) sia nelle funzioni che scrivono nel
# database (split_cloud_material / promote_cloud_material), così non può essere aggirato.
def _rd_gate(quality_status):
    """Restituisce (consentito: bool, messaggio: str) per split / passaggio in R&D."""
    code = _qs_code(quality_status)   # [CLAUDE FIX B9] confronto sul codice, non più su pezzi di testo
    if code == QS_REJECTED:
        return False, "❌ Coil NON CONFORME: non può essere tagliato né portato in R&D."
    if code in (QS_VERIFIED, QS_CONDITIONAL):
        return True, ""
    return False, ("🔒 Coil non ancora verificato: esegui prima le prove di trazione nella sezione "
                   f"'Quality Verification Hub'. In R&D possono andare solo i coil '{QS_LABELS[QS_VERIFIED]}' o "
                   f"'{QS_LABELS[QS_CONDITIONAL]}' (entro tolleranza).")
# [END CLAUDE FIX A3] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX B1] -------------------------------------------------------------------------------------------------
# Tolleranze della Quality Verification (decisione utente: 10 MPa e 5 %). Unico punto di definizione: usate nel
# calcolo, nei messaggi a video e salvate con le prove (lab_tensile_json). Prima il codice usava 30 MPa / 7 % mentre
# i testi a video indicavano 10 MPa / 5 %.
#   - snervamento e resistenza: media prove >= valore certificato - 10 MPa
#   - allungamento:            media prove >= valore certificato - 5 % DEL VALORE (es. 25 % -> minimo 23,75 %)
#     [CLAUDE FIX B1b] correzione su indicazione utente: prima veniva sottratto 5 punti percentuali (25 % -> 20 %)
QV_STRESS_ALLOWANCE_MPA = 10.0
# [CLAUDE FIX QV3] tolleranza sull'allungamento portata dal 5 % al 10 % DEL VALORE di certificato (decisione utente
# 14/12/2026; es. 31 % -> minimo 27,9 %, prima 29,45 %). Snervamento / resistenza invariati (10 MPa). Calcolo, testi
# a video e dati salvati con le prove si aggiornano da soli perché usano questa costante. Le verifiche già salvate
# restano come sono (in lab_tensile_json.allowance resta la tolleranza usata in quel momento).
QV_ELONG_ALLOWANCE_PCT = 10.0   # [CLAUDE FIX QV3] prima 5.0
# [END CLAUDE FIX B1] ---------------------------------------------------------------------------------------------

def split_cloud_material(parent_id, children_list, auto_promote_rd=True):
    """Splits a parent coil into a dynamic number of child coils and zeros out the parent stock."""
    with conn.session as s:
        parent_res = s.execute(
            text("SELECT * FROM materials WHERE id = :id"), 
            {"id": int(parent_id)}
        ).mappings().first()
        
        if not parent_res:
            raise Exception("Parent material not found.")

        # [CLAUDE FIX A3] blocco lato database: split solo per coil verificati (vedi _rd_gate)
        gate_ok, gate_msg = _rd_gate(parent_res.get("quality_status"))
        if not gate_ok:
            raise ValueError(gate_msg)

        parent_lotto = parent_res['lotto_number'] if parent_res['lotto_number'] else parent_res['lotto_figlio']
        
        # Determine promotion status based on the flag
        promoted_val = 1 if auto_promote_rd else 0
        # [CLAUDE FIX B9] posizione dei figli in hub_section (prima: hub_section copiata dal padre = 'PROD' e solo
        # is_promoted = 1). Figli in R&D -> 'RD'; altrimenti la sezione del padre.
        child_hub = LOC_RD if auto_promote_rd else (parent_res.get("hub_section") or LOC_PROD)
        promoted_val = 1 if child_hub == LOC_RD else 0

        # [CLAUDE FIX A2] -----------------------------------------------------------------------------------------
        # PROBLEMA: i coil figli venivano creati SENZA stato qualità e senza i dati di laboratorio del padre.
        # Un padre "Verified ✅" generava figli con stato vuoto -> in R&D il filtro "Verified" non li trovava e
        # la verifica di laboratorio andava persa proprio nel passaggio Produzione -> R&D.
        # SOLUZIONE: i figli sono lo stesso acciaio del padre (stessa colata, stesse prove), quindi ereditano:
        #   - quality_status (Verified / Standby / ...)
        #   - risultati prove di trazione dog-bone (calculated_*, experimental_curves_json)
        #   - analisi chimica spettrometro (spectrometer_data_json, *_pct, carbon_equivalent_cev)
        #   - codice commerciale e descrizione (codice, description)
        # Le colonne vengono copiate solo se presenti nella tabella (lista fissa, nessun input utente nella query).
        INHERITED_COLUMNS = [
            "quality_status", "codice", "description",
            "calculated_e_gpa", "calculated_sigy_mpa", "calculated_uts_mpa", "calculated_elongation_pct",
            "experimental_curves_json", "spectrometer_data_json", "carbon_equivalent_cev",
            "c_pct", "si_pct", "mn_pct", "p_pct", "s_pct", "cr_pct", "mo_pct", "ni_pct", "cu_pct", "al_pct",
            "as_pct", "nb_pct", "sn_pct", "ti_pct", "w_pct", "b_pct", "co_pct", "pb_pct", "v_pct", "zn_pct",
            "mg_pct", "ce_pct", "la_pct", "fe_pct",
            # [CLAUDE FIX A6] prove di trazione della Quality Verification
            "lab_tensile_json", "lab_yield_avg_mpa", "lab_uts_avg_mpa", "lab_elong_avg_pct", "lab_test_date",
        ]
        inherited_cols = [c for c in INHERITED_COLUMNS if c in parent_res.keys()]
        inherited_values = {}
        for c in inherited_cols:
            v = parent_res[c]
            # spectrometer_data_json è JSONB: il driver lo restituisce come dict -> va riconvertito in testo JSON
            if isinstance(v, (dict, list)):
                v = json.dumps(v)
            if c == "quality_status":
                v = _qs_code(v)   # [CLAUDE FIX B9] il figlio eredita lo stato come codice (anche da padri non convertiti)
            inherited_values[f"inh_{c}"] = v
        inh_cols_sql = "".join(f", {c}" for c in inherited_cols)
        inh_vals_sql = "".join(f", :inh_{c}" for c in inherited_cols)
        new_child_ids = []
        # [END CLAUDE FIX A2] -------------------------------------------------------------------------------------

        # Insert each child dynamically
        for child in children_list:
            res_child = s.execute(
                text(f"""
                    INSERT INTO materials (
                        parent_id, family, hub_section, grade, thickness, 
                        yield_mpa, uts_mpa, elongation_pct, coil_weight_kg, 
                        coil_length_mm, rd_remaining_weight_kg, rd_remaining_length_mm, 
                        lotto_number, lotto_figlio, provider, certificate_url, is_promoted{inh_cols_sql}
                    ) VALUES (
                        :parent_id, :family, :hub_section, :grade, :thickness, 
                        :yield_mpa, :uts_mpa, :elongation_pct, :coil_weight_kg, 
                        :coil_length_mm, :rd_remaining_weight_kg, :rd_remaining_length_mm, 
                        :lotto_number, :lotto_figlio, :provider, :certificate_url, :is_promoted{inh_vals_sql}
                    )
                    RETURNING id
                """),   # [CLAUDE FIX A2] aggiunte colonne ereditate + RETURNING id del figlio
                {
                    "parent_id": parent_id,
                    "family": parent_res.get("family", "METALS"),
                    "hub_section": child_hub,   # [CLAUDE FIX B9]
                    "grade": parent_res["grade"],
                    "thickness": parent_res["thickness"],
                    "yield_mpa": parent_res["yield_mpa"],
                    "uts_mpa": parent_res["uts_mpa"],
                    "elongation_pct": parent_res["elongation_pct"],
                    "coil_weight_kg": child["weight"],
                    "coil_length_mm": child["length"],
                    "rd_remaining_weight_kg": child["weight"],
                    "rd_remaining_length_mm": child["length"],
                    "lotto_number": parent_lotto,
                    "lotto_figlio": child["lotto"],
                    "provider": parent_res["provider"],
                    "certificate_url": parent_res.get("certificate_url"),
                    "is_promoted": promoted_val,
                    **inherited_values   # [CLAUDE FIX A2] valori ereditati dal padre
                }
            )
            new_child_ids.append(int(res_child.scalar()))   # [CLAUDE FIX A2]

        
        # [CLAUDE FIX B7] sfrido di taglio = residuo del padre non assegnato ai componenti, scritto nelle note
        # (rd_notes) del padre e dei componenti. Calcolato qui dai dati del database (valori di riferimento).
        p_width = _safe_num(parent_res.get("rd_remaining_length_mm"), None)
        if p_width is None or p_width <= 0:
            p_width = _safe_num(parent_res.get("coil_length_mm"))
        p_weight = _safe_num(parent_res.get("rd_remaining_weight_kg"), None)
        if p_weight is None or p_weight <= 0:
            p_weight = _safe_num(parent_res.get("coil_weight_kg"))
        scrap_mm, scrap_kg = _split_scrap(p_width, p_weight, [c["length"] for c in children_list])
        child_codes = ", ".join(str(c["lotto"]) for c in children_list)
        child_widths = " + ".join(f"{float(c['length']):.0f}" for c in children_list)
        split_note = (f"{time.strftime('%d/%m/%Y')} Split di {parent_lotto or 'coil'} ({p_width:.0f} mm) in "
                      f"{len(children_list)} coil: {child_codes} ({child_widths} mm) "
                      f"- sfrido {scrap_mm:.0f} mm ≈ {scrap_kg:.0f} kg")
        _append_note = """
                rd_notes = CASE WHEN rd_notes IS NULL OR rd_notes = '' THEN :note
                                ELSE rd_notes || ' | ' || :note END"""

        s.execute(
            text(f"""
                UPDATE materials 
                SET rd_remaining_weight_kg = 0.0, 
                    rd_remaining_length_mm = 0.0,{_append_note}
                WHERE id = :id
            """),
            {"id": int(parent_id), "note": split_note}
        )
        for cid in new_child_ids:   # [CLAUDE FIX B7] stessa nota sui componenti (visibile in R&D)
            s.execute(text(f"UPDATE materials SET{_append_note} WHERE id = :id"), {"id": cid, "note": split_note})
        s.commit()

    # [CLAUDE FIX A2] Copia nella sessione corrente dei dati di laboratorio/chimica del padre sui figli:
    # le cache st.session_state vengono caricate solo all'avvio, senza questa copia i figli apparirebbero in R&D
    # senza curve e analisi chimica fino al riavvio dell'app.
    pid = int(parent_id)
    for cache_name in ("experimental_curves", "chemical_reports"):
        cache = st.session_state.get(cache_name)
        if isinstance(cache, dict) and pid in cache:
            for cid in new_child_ids:
                cache[cid] = cache[pid]
    return new_child_ids

def log_material_consumption(material_id, weight_used_kg, length_used_mm, notes=""):
    """Deducts used weight/length from the selected material batch safely and clears cache."""
    with conn.session as s:
        s.execute(
            text("""
                UPDATE materials 
                SET rd_remaining_weight_kg = GREATEST(0.0, COALESCE(rd_remaining_weight_kg, coil_weight_kg) - :w_used),
                    rd_remaining_length_mm = GREATEST(0.0, COALESCE(rd_remaining_length_mm, coil_length_mm) - :l_used),
                    rd_notes = CASE 
                        WHEN rd_notes IS NULL OR rd_notes = '' THEN :notes
                        ELSE rd_notes || ' | ' || :notes
                    END
                WHERE id = :mat_id
            """),
            {"w_used": weight_used_kg, "l_used": length_used_mm, "notes": notes, "mat_id": int(material_id)}
        )
        s.commit()
    st.cache_data.clear()

def promote_cloud_material(material_id):
    """Marks batch as promoted while keeping it visible in Production Hub."""
    with conn.session as s:
        # [CLAUDE FIX A3] blocco lato database: in R&D solo coil verificati (vedi _rd_gate)
        q_stat = s.execute(text('SELECT quality_status FROM materials WHERE id = :id'), {"id": int(material_id)}).scalar()
        gate_ok, gate_msg = _rd_gate(q_stat)
        if not gate_ok:
            raise ValueError(gate_msg)
        # [CLAUDE FIX B9] la posizione è hub_section; is_promoted aggiornata insieme (compatibilità)
        s.execute(text("UPDATE materials SET hub_section = 'RD', is_promoted = 1 WHERE id = :id"), {"id": int(material_id)})
        s.commit()

def delete_cloud_material(material_id):
    """Deletes a material batch, safely handling child foreign key constraints by unlinking."""
    with conn.session as s:
        s.execute(
            text('UPDATE materials SET parent_id = NULL WHERE parent_id = :id'), 
            {"id": int(material_id)}
        )
        s.execute(
            text('DELETE FROM materials WHERE id = :id'), 
            {"id": int(material_id)}
        )
        s.commit()

    if "chemical_reports" in st.session_state and material_id in st.session_state.chemical_reports:
        del st.session_state.chemical_reports[material_id]
        
    if "experimental_curves" in st.session_state and material_id in st.session_state.experimental_curves:
        del st.session_state.experimental_curves[material_id]
        
    st.cache_data.clear()

def demote_cloud_material(material_id):
    """Un-promote batch so it returns to production and leaves R&D deck."""
    # [CLAUDE FIX B12] -------------------------------------------------------------------------------------------
    # Prima "Un-promote" cancellava anche i risultati delle curve dog-bone (experimental_curves_json e
    # calculated_*), che andavano persi definitivamente. I dati di laboratorio appartengono al coil, non alla
    # posizione: ora "Un-promote" cambia SOLO la posizione (torna in produzione) e conserva tutti i dati
    # (curve dog-bone, prove di trazione, analisi chimica, stato qualità). Se il coil viene riportato in R&D li ritrova.
    with conn.session as s:
        s.execute(text('''
            UPDATE materials
            SET is_promoted = 0,   -- [CLAUDE FIX B9] posizione = hub_section, is_promoted allineata
                hub_section = CASE WHEN hub_section = 'RD' OR hub_section IS NULL THEN 'PROD' ELSE hub_section END
            WHERE id = :id
        '''), {"id": int(material_id)})
        s.commit()
    st.cache_data.clear()
    # [END CLAUDE FIX B12] ---------------------------------------------------------------------------------------

def _safe_num(val, default=0.0):
    """[CLAUDE FIX B3] Converte un valore dal DB in float per i campi dei form Edit.
    Campi lasciati vuoti nel Manual Form vengono salvati come NULL -> NaN in pandas: senza questo controllo
    il form Edit riceveva NaN come valore iniziale e lo riscriveva nel database."""
    try:
        f = float(val)
        return default if np.isnan(f) else f
    except (TypeError, ValueError):
        return default

def update_cloud_material(
    mat_id, 
    grade, 
    thickness, 
    yield_mpa, 
    uts_mpa, 
    elongation_pct, 
    lotto_number, 
    lotto_figlio, 
    provider, 
    coil_weight_kg, 
    coil_length_mm,
    uploaded_file=None 
):
    cert_url = None
    cert_upload_ok = True   # [CLAUDE FIX C1] esito upload restituito al chiamante
    if uploaded_file is not None and storage_client is None:   # [CLAUDE FIX C1b/C2] nessuna chiave Storage configurata
        cert_upload_ok = False
        st.error(STORAGE_KEY_MISSING_MSG)
    elif uploaded_file is not None:
        file_path = f"certs/{mat_id}_{_safe_storage_name(uploaded_file.name)}"   # [CLAUDE FIX C1] nome sicuro
        try:
            # [CLAUDE FIX C1] storage_client al posto di supabase_client.storage (vedi init_storage_client)
            storage_client.from_("certificate_storage").upload(
                file_path, 
                uploaded_file.getvalue(), 
                file_options={"upsert": "true", "content-type": uploaded_file.type}
            )
            res = storage_client.from_("certificate_storage").get_public_url(file_path)   # [CLAUDE FIX C1]
            cert_url = res.get("publicUrl") or res.get("public_url") if isinstance(res, dict) else res
        except Exception as e:
            cert_upload_ok = False   # [CLAUDE FIX C1]
            st.error(f"Detailed Upload Error: {str(e)}{_storage_error_hint(e)}")   # [CLAUDE FIX C2] + suggerimento

    # [CLAUDE FIX B3] -----------------------------------------------------------------------------------------------
    # PROBLEMA: dopo "Save Changes" peso e larghezza nella tabella "Production Batch Queue" non cambiavano.
    # Causa: l'UPDATE modificava solo coil_weight_kg / coil_length_mm (valori originali), mentre la tabella, le card
    # del Warehouse e l'R&D Deck mostrano le giacenze residue rd_remaining_weight_kg / rd_remaining_length_mm,
    # che restavano quelle dell'inserimento iniziale.
    # SOLUZIONE: le giacenze residue vengono aggiornate della stessa differenza (nuovo - vecchio) applicata al valore
    # originale. Così:
    #   - coil appena inserito (residuo = originale)  -> residuo = nuovo valore inserito
    #   - coil già parzialmente consumato in R&D        -> il consumo registrato viene mantenuto
    #   - coil padre già splittato (ha figli)          -> il residuo resta 0 (il materiale è nei figli)
    # In PostgreSQL le espressioni nel SET leggono i valori PRIMA dell'aggiornamento, quindi (:nuovo - coil_weight_kg)
    # è proprio la differenza tra nuovo e vecchio valore.
    # Le due query duplicate (con / senza certificato) sono state unificate: certificate_url si aggiorna solo se
    # è stato caricato un nuovo file (COALESCE con il valore esistente).
    with conn.session as s:
        s.execute(
            text("""
                UPDATE materials SET 
                    grade = :grade,
                    thickness = :thickness,
                    yield_mpa = :yield_mpa,
                    uts_mpa = :uts_mpa,
                    elongation_pct = :elongation_pct,
                    lotto_number = :lotto_number,
                    lotto_figlio = :lotto_figlio,
                    provider = :provider,
                    rd_remaining_weight_kg = CASE
                        WHEN EXISTS (SELECT 1 FROM materials c WHERE c.parent_id = materials.id) THEN 0.0
                        ELSE GREATEST(0.0, COALESCE(rd_remaining_weight_kg, coil_weight_kg, 0.0)
                                           + (:coil_weight_kg - COALESCE(coil_weight_kg, 0.0)))
                    END,
                    rd_remaining_length_mm = CASE
                        WHEN EXISTS (SELECT 1 FROM materials c WHERE c.parent_id = materials.id) THEN 0.0
                        ELSE GREATEST(0.0, COALESCE(rd_remaining_length_mm, coil_length_mm, 0.0)
                                           + (:coil_length_mm - COALESCE(coil_length_mm, 0.0)))
                    END,
                    coil_weight_kg = :coil_weight_kg,
                    coil_length_mm = :coil_length_mm,
                    certificate_url = COALESCE(:certificate_url, certificate_url)
                WHERE id = :id
            """),
            params={
                "id": int(mat_id), "grade": grade, "thickness": float(thickness),
                "yield_mpa": float(yield_mpa), "uts_mpa": float(uts_mpa),
                "elongation_pct": float(elongation_pct), "lotto_number": lotto_number,
                "lotto_figlio": lotto_figlio, "provider": provider,
                "coil_weight_kg": float(coil_weight_kg), "coil_length_mm": float(coil_length_mm),
                "certificate_url": cert_url
            }
        )
        s.commit()
    return cert_upload_ok   # [CLAUDE FIX C1] False = dati salvati ma certificato NON caricato
    # [END CLAUDE FIX B3] -------------------------------------------------------------------------------------------

#########################################################################################################################################################


#########################################################################################################################################################
##############################################  REGULATORY COMPLIANCE HELPER FUNCTIONS ##################################################################

# [CLAUDE FIX B16] -------------------------------------------------------------------------------------------------
# Limiti di norma per il riquadro informativo "Cert vs EN" dell'R&D Deck (NON influisce sulla verifica di
# laboratorio B2 né sul passaggio in R&D A3).
# Prima: get_en10025_limits riconosceva solo "S355", "S275", "S500" cercando un pezzo di testo nel nome; ogni altro
# grado veniva trattato come S235; gli acciai S…MC (EN 10149-2) venivano confusi con la EN 10025; si controllava
# solo lo snervamento. Ora (decisione utente 30/11/2026):
#   - tutti i gradi della UNI EN 10025-2 e della UNI EN 10149-2, riconosciuti con il nome completo;
#   - controllo di snervamento minimo ReH e intervallo di resistenza Rm in funzione dello spessore;
#   - allungamento NON controllato (scelta utente);
#   - grado non in tabella / spessore fuori norma -> "⚪" invece di un confronto sbagliato.
# [CLAUDE FIX B16b] Valori CONFERMATI dall'utente il 30/11/2026 confrontandoli con le norme aziendali:
#     tolte le marcature "verificare": True (sparisce "(*valori da confermare)" nel riquadro Cert vs EN).
#     Il campo "verificare" resta gestito dal codice: per una futura voce incerta basta aggiungere "verificare": True.
#     Le tabelle sono l'unico punto da modificare per correggere o aggiungere valori.

# --- UNI EN 10025-2 (acciai non legati per impieghi strutturali) ---------------------------------------------------
# ReH minimo [MPa] per classi di spessore: limiti superiori delle classi in mm
EN10025_REH_T = [16, 40, 63, 80, 100, 150, 200, 250]
# Rm [MPa] per classi di spessore: (spessore max della classe, Rm min, Rm max); la prima classe è t < 3 mm
EN10025_RM_T = [3, 100, 150, 250]
EN10025_2 = {
    #  grado  sottogradi ammessi          ReH per classe di spessore                    Rm per classe (<3 / 3-100 / 100-150 / 150-250)
    "S235": {"sub": ("JR", "J0", "J2"),       "reh": [235, 225, 215, 215, 215, 195, 185, 175], "rm": [(360, 510), (360, 510), (350, 500), (340, 490)]},
    "S275": {"sub": ("JR", "J0", "J2"),       "reh": [275, 265, 255, 245, 235, 225, 215, 205], "rm": [(430, 580), (410, 560), (400, 540), (380, 540)]},
    "S355": {"sub": ("JR", "J0", "J2", "K2"), "reh": [355, 345, 335, 325, 315, 295, 285, 275], "rm": [(510, 680), (470, 630), (450, 600), (450, 600)]},
    "S460": {"sub": ("JR", "J0", "J2", "K2"), "reh": [460, 440, 420, 400, 390],                "rm": [(550, 720), (540, 720)]},
    "S500": {"sub": ("J0",),                  "reh": [500, 480, 460, 450, 450],                "rm": [(580, 760), (580, 760)]},
    "E295": {"sub": ("",),                    "reh": [295, 285, 275, 265, 255, 245, 235, 225], "rm": [(490, 660), (470, 610), (450, 610), (440, 610)]},
    "E335": {"sub": ("",),                    "reh": [335, 325, 315, 305, 295, 275, 265, 255], "rm": [(590, 770), (570, 710), (550, 710), (540, 710)]},
    "E360": {"sub": ("",),                    "reh": [360, 355, 345, 335, 325, 305, 295, 285], "rm": [(690, 900), (670, 830), (650, 830), (640, 830)]},
}

# --- UNI EN 10149-2 (laminati piani a caldo per formatura a freddo, stato termomeccanico "MC") --------------------
# reh: ReH minimo; reh_over8: ReH per spessori > 8 mm (solo dove diverso); rm: (min, max); t_max: spessore max [mm]
EN10149_2 = {
    "S315MC": {"reh": 315, "rm": (390, 510),  "t_max": 20},
    "S355MC": {"reh": 355, "rm": (430, 550),  "t_max": 20},
    "S420MC": {"reh": 420, "rm": (480, 620),  "t_max": 20},
    "S460MC": {"reh": 460, "rm": (520, 670),  "t_max": 20},
    "S500MC": {"reh": 500, "rm": (550, 700),  "t_max": 20},
    "S550MC": {"reh": 550, "rm": (600, 760),  "t_max": 20},
    "S600MC": {"reh": 600, "rm": (650, 820),  "t_max": 20},
    "S650MC": {"reh": 650, "reh_over8": 630, "rm": (700, 880), "t_max": 20},
    "S700MC": {"reh": 700, "reh_over8": 680, "rm": (750, 950), "t_max": 20},
    "S900MC": {"reh": 900, "rm": (930, 1200), "t_max": 10},
    "S960MC": {"reh": 960, "rm": (980, 1250), "t_max": 10},
}

# [CLAUDE FIX GR1] -------------------------------------------------------------------------------------------------
# ELENCO A DISCESA DEGLI ACCIAI (richiesta utente 30/11/2026): nel Manual Form e nel form Edit il grade non si scrive
# più a mano (errori di battitura -> coil non raggruppati, filtri e controllo Cert vs EN che non li riconoscono)
# ma si sceglie da un elenco costruito dalle tabelle di norma qui sopra:
#   - UNI EN 10025-2: grado + sottogrado ammesso (S235JR, S235J0, ... S500J0, E295, E335, E360);
#   - UNI EN 10149-2: S315MC ... S960MC.
# Per aggiungere un acciaio basta aggiungerlo alle tabelle EN10025_2 / EN10149_2 (compare da solo nell'elenco).
# Decisione utente: voce "Altro (fuori norma)" per acciai non in elenco, con il nome scritto in un campo apposito
# (il riquadro Cert vs EN mostrerà "⚪ grado non in tabella").
GRADE_OTHER = "Altro (fuori norma)"
STEEL_GRADE_OPTIONS = (
    [g + sub for g, d in EN10025_2.items() for sub in d["sub"]] + list(EN10149_2.keys())
)

def _grade_norm(name):
    """Nome del grado confrontabile: maiuscolo, senza spazi e trattini."""
    return str(name or "").upper().replace(" ", "").replace("-", "")

def _grade_select(label, current="", key=None):
    """Elenco a discesa del grade + campo per "Altro". Restituisce il grade scelto (stringa, "" se non scelto).
    current: grade già salvato (form Edit): se è in elenco viene preselezionato, altrimenti si preseleziona
    "Altro" con il nome attuale nel campo (nulla va perso, es. "S355J2+N")."""
    options = STEEL_GRADE_OPTIONS + [GRADE_OTHER]
    cur = "" if current is None or str(current).strip().lower() in ("", "none", "nan") else str(current).strip()
    norm_map = {_grade_norm(g): i for i, g in enumerate(STEEL_GRADE_OPTIONS)}
    if not cur:
        index, other_value = None, ""
    elif _grade_norm(cur) in norm_map:
        index, other_value = norm_map[_grade_norm(cur)], ""
    else:
        index, other_value = len(options) - 1, cur
    choice = st.selectbox(label, options=options, index=index, placeholder="Scegli l'acciaio…",
                          key=f"{key}_sel" if key else None)
    # dentro un form il campo non può comparire/sparire al cambio di scelta: è sempre visibile, usato solo con "Altro"
    other = st.text_input(f"Grade fuori elenco (solo con '{GRADE_OTHER}')", value=other_value,
                          key=f"{key}_other" if key else None)
    if choice == GRADE_OTHER:
        return other.strip()
    return choice or ""
# [END CLAUDE FIX GR1] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX COMP5] -----------------------------------------------------------------------------------------------
# Regole dei componenti (Area Components Warehouse), decise dall'utente 15/12/2026, valide OVUNQUE (Manual Form,
# tabella, import .txt):
#   - "Codice": salvato sempre in MAIUSCOLO (qualsiasi carattere ammesso; spazi iniziali/finali tolti).
#     Streamlit non può trasformare le lettere mentre si scrive: la conversione avviene al salvataggio.
#   - "Quantity": obbligatoria, numero INTERO >= 1 (niente decimali). Nel database la colonna resta di testo:
#     viene scritto sempre l'intero (es. "12").
COMP_QTY_MIN = 1

def _comp_codice(v):
    """Codice del componente in maiuscolo ('' se vuoto)."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    return str(v).strip().upper()

def _comp_qty(v):
    """Quantità come intero >= COMP_QTY_MIN; None se vuota, non numerica, con decimali o minore del minimo."""
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)) or str(v).strip() == "":
            return None
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    if not f.is_integer() or f < COMP_QTY_MIN:
        return None
    return int(f)
# [END CLAUDE FIX COMP5] -------------------------------------------------------------------------------------------


def get_en_limits(grade, thickness):
    """Restituisce (limiti, motivo). limiti = {"norma","grado","min_yield","min_uts","max_uts","verificare"};
    se il grado non è in tabella o lo spessore è fuori norma: (None, motivo)."""
    g = str(grade or "").upper().replace(" ", "").replace("-", "")
    g = g.split("+")[0]                      # toglie lo stato di fornitura (+AR, +N, ...)
    try:
        t = float(thickness)
    except (TypeError, ValueError):
        return None, "spessore mancante"
    if np.isnan(t) or t <= 0:
        return None, "spessore mancante"

    # EN 10149-2: S...MC (controllato per primo: "S355MC" contiene anche "S355")
    m = re.match(r"^S(\d{3})MC", g)
    if m:
        key = f"S{m.group(1)}MC"
        d = EN10149_2.get(key)
        if d is None:
            return None, f"{key} non presente nella EN 10149-2"
        if t > d["t_max"]:
            return None, f"{key}: spessore {t:g} mm oltre il massimo di norma ({d['t_max']} mm)"
        reh = d.get("reh_over8", d["reh"]) if t > 8 else d["reh"]
        return {"norma": "EN 10149-2", "grado": key, "min_yield": reh, "min_uts": d["rm"][0], "max_uts": d["rm"][1],
                "verificare": d.get("verificare", False)}, ""

    # EN 10025-2: S235/S275/S355/S460/S500 (+ sottogrado JR/J0/J2/K2) ed E295/E335/E360
    m = re.match(r"^(S235|S275|S355|S460|S500|E295|E335|E360)(JR|J0|J2|K2)?(?![0-9])", g)
    if m:
        base, sub = m.group(1), m.group(2) or ""
        d = EN10025_2[base]
        if sub and sub not in d["sub"]:
            return None, f"{base}{sub} non previsto dalla EN 10025-2"
        reh = next((v for lim, v in zip(EN10025_REH_T, d["reh"]) if t <= lim), None)
        if t < 3:
            rm = d["rm"][0]
        else:
            rm = next((v for lim, v in zip(EN10025_RM_T[1:], d["rm"][1:]) if t <= lim), None)
        if reh is None or rm is None:
            return None, f"{base}{sub}: spessore {t:g} mm fuori dalla tabella"
        return {"norma": "EN 10025-2", "grado": f"{base}{sub}" if sub else base, "min_yield": reh,
                "min_uts": rm[0], "max_uts": rm[1], "verificare": d.get("verificare", False)}, ""

    return None, f"grado '{grade}' non in tabella (EN 10025-2 / EN 10149-2)"


def cert_vs_en_badge(grade, thickness, cert_yield, cert_uts):
    """Testo del riquadro "Cert vs EN": confronto dei valori del CERTIFICATO con ReH min e intervallo Rm della norma."""
    lim, why = get_en_limits(grade, thickness)
    if lim is None:
        return f"⚪ {why}"
    cy, cu = _safe_num(cert_yield), _safe_num(cert_uts)
    if cy <= 0 or cu <= 0:
        return f"⚪ {lim['norma']} {lim['grado']}: valori del certificato mancanti"
    flag = " (*valori da confermare)" if lim["verificare"] else ""
    problems = []
    if cy < lim["min_yield"]:
        problems.append(f"ReH {cy:.0f} < {lim['min_yield']}")
    if not (lim["min_uts"] <= cu <= lim["max_uts"]):
        problems.append(f"Rm {cu:.0f} fuori {lim['min_uts']}–{lim['max_uts']}")
    if problems:
        return f"⚠️ {lim['norma']} {lim['grado']}: " + "; ".join(problems) + flag
    return (f"✅ {lim['norma']} {lim['grado']} (ReH ≥ {lim['min_yield']}, Rm {lim['min_uts']}–{lim['max_uts']})" + flag)


def get_en10025_limits(grade, thickness):
    """[CLAUDE FIX B16] Mantenuta per compatibilità: usa la nuova tabella; se il grado non è riconosciuto
    restituisce limiti nulli (prima restituiva i limiti S235)."""
    lim, _ = get_en_limits(grade, thickness)
    if lim is None:
        return {"min_yield": None, "min_uts": None, "max_uts": None}
    return {"min_yield": lim["min_yield"], "min_uts": lim["min_uts"], "max_uts": lim["max_uts"]}
# [END CLAUDE FIX B16] ---------------------------------------------------------------------------------------------

# [CLAUDE FIX LR1] -------------------------------------------------------------------------------------------------
# Richiesta utente: in R&D evidenziare in ROSSO i valori di laboratorio inferiori a quelli del certificato
# (caso tipico: stato "Conditionally Verified", valori sotto il certificato ma entro la tolleranza).
# Il confronto è sempre laboratorio vs certificato; un valore di laboratorio uguale o superiore resta normale.
LAB_LOW_COLOR = "#D32F2F"   # rosso usato per evidenziare

def _lab_is_low(lab_value, cert_value):
    """True se il valore di laboratorio è presente e inferiore al valore del certificato (presente e > 0)."""
    try:
        lv, cv = float(lab_value), float(cert_value)
    except (TypeError, ValueError):
        return False
    if np.isnan(lv) or np.isnan(cv) or cv <= 0:
        return False
    return lv < cv

# [CLAUDE FIX EL1] Richiesta utente 01/12/2026: nel titolo della card R&D anche l'ALLUNGAMENTO A% (certificato e
# laboratorio), oltre a snervamento e resistenza: [Cert: YS, UTS, A% | Lab: YS, UTS, A%].
# A% di laboratorio inferiore al certificato -> rosso con ▼ (come YS/UTS, LR1).
# [CLAUDE FIX LAB1] I dati di laboratorio vengono solo dalle prove di trazione del Production Hub (niente stime dog-bone).
def _elong_txt(v):
    """Allungamento [%] in forma breve: 25 -> "25%", 24.5 -> "24.5%"; mancante -> "-"."""
    f = _safe_num(v, None)
    return "-" if f is None or f <= 0 else f"{round(f, 1):g}%"

def _card_title_html(info):
    """Titolo della card R&D ([Cert: YS, UTS, A% | Lab: YS, UTS, A%]) con i valori Lab bassi in rosso."""
    _html = html   # [CLAUDE FIX C] modulo html importato in testa al file
    def _lab_html(lab_v, cert_v, txt=None):
        if lab_v is None:
            return "-"
        txt = txt if txt is not None else f"{float(lab_v):.0f}"
        if _lab_is_low(lab_v, cert_v):
            return f'<span style="color:{LAB_LOW_COLOR};font-weight:700;">{txt}▼</span>'
        return txt
    lab_y = _lab_html(info.get("lab_yield_MPa"), info.get("cert_yield_MPa"))
    lab_u = _lab_html(info.get("lab_uts_MPa"), info.get("cert_uts_MPa"))
    # [CLAUDE FIX EL1] allungamento ([CLAUDE FIX LAB1] solo dalle prove di trazione: tolto il "≈" delle stime dog-bone)
    lab_e_val = info.get("lab_elong_pct")
    lab_e = _lab_html(lab_e_val, info.get("cert_elong_pct"), _elong_txt(lab_e_val)) \
        if _safe_num(lab_e_val, None) else "-"
    prefix = _html.escape(str(info.get("title_prefix") or ""))
    # [CLAUDE FIX UI1] titolo su due righe (richiesta utente 01/12/2026): 1ª riga coil fino all'ID, 2ª riga i valori
    # carattere fisso 13px e "nowrap": ogni riga resta intera (su schermi stretti compare una barretta di scorrimento
    # orizzontale invece di andare a capo a metà)
    _cs = 'style="font-size:13px;white-space:nowrap;"'
    return (f'<div style="overflow-x:auto;"><h4 style="margin:0;line-height:1.9;"><code {_cs}>{prefix}</code><br>'
            f'<code {_cs}>[Cert: {float(info.get("cert_yield_MPa") or 0):.0f}, '
            f'{float(info.get("cert_uts_MPa") or 0):.0f}, {_elong_txt(info.get("cert_elong_pct"))} | '
            f'Lab: {lab_y}, {lab_u}, {lab_e}]</code></h4></div>')
# [END CLAUDE FIX LR1] ---------------------------------------------------------------------------------------------


def determine_status(row):
    """Scritta della colonna "Status" della Production Batch Queue."""
    # [CLAUDE FIX C] Unica versione. Prima esistevano due funzioni con lo stesso nome: questa (mai usata) e una copia
    # interna alla sezione Production Batch Queue (usata), con regole diverse. Ora c'è solo questa, con le regole
    # della copia usata:
    # [CLAUDE FIX A2b] i coil già passati in R&D (figli dello split o "Move to R&D") mostrano sempre "🔬 R&D";
    # lo stato qualità resta salvato nel database e si vede nell'R&D Deck (riga "Status:" della card).
    if _is_in_rd(row):   # [CLAUDE FIX B9] posizione da hub_section
        return "🔬 R&D"
    q_status = row.get("quality_status")
    if q_status and pd.notna(q_status) and str(q_status).strip() != "":
        return _qs_label(q_status)   # [CLAUDE FIX B9] scritta da QS_LABELS
    rem_w = row.get("rd_remaining_weight_kg")
    if rem_w is not None and pd.notna(rem_w) and float(rem_w) <= 0.001:
        return "🔴 Not Available"
    return QS_LABELS[QS_PENDING]   # [CLAUDE FIX B9]
    
#### upload chemical composition.. from LAB  

def parse_metal_power_excel(uploaded_file):
    """Parses Metal Power Spectrometer Excel reports, drops Date/Time, and cleans symbol values."""
    try:
        # [CLAUDE FIX B14b] Il campo di caricamento accetta anche i CSV, ma prima venivano letti sempre come Excel
        # (errore "Error parsing spectrometer report"). Ora il CSV viene letto con pd.read_csv (separatore rilevato
        # automaticamente: virgola o punto e virgola).
        if str(getattr(uploaded_file, "name", "")).lower().endswith(".csv"):
            df_raw = pd.read_csv(uploaded_file, header=None, sep=None, engine="python", dtype=str)
        else:
            df_raw = pd.read_excel(uploaded_file, header=None, engine="calamine")
        
        header_row_idx = None
        for idx, row in df_raw.iterrows():
            row_str_vals = [_spec_col_name(val) for val in row.values if val is not None]   # [CLAUDE FIX B14b] "C   (%)" -> "C (%)"
            if "Elements" in row_str_vals or any("C (%)" in val for val in row_str_vals):
                header_row_idx = idx
                break
        
        if header_row_idx is not None:
            df_raw.columns = [str(col).strip() for col in df_raw.iloc[header_row_idx].values]
            df = df_raw.iloc[header_row_idx + 1:].reset_index(drop=True)
        else:
            df = df_raw
            df.columns = [str(col).strip() for col in df.iloc[0].values]
            df = df.iloc[1:].reset_index(drop=True)
            
        df.columns = [_spec_col_name(col) for col in df.columns]   # [CLAUDE FIX B14b] spazi multipli ridotti a uno
        
        # Drop Date/Time column if it exists
        if "Date/Time" in df.columns:
            df = df.drop(columns=["Date/Time"])
            
        mean_row = df[df.iloc[:, 0].astype(str).str.contains("Mean", case=False, na=False)]
        if not mean_row.empty:
            target_data = mean_row.iloc[0]
        else:
            target_data = df.iloc[-1]
            
        composition = {}
        for col in df.columns:
            if "(%)" in col:
                val_str = str(target_data[col]).strip()
                # [CLAUDE FIX B14b] Prima il "-" veniva tolto ovunque nel valore (es. "1E-3" diventava "1E3" = 1000).
                # Ora si tolgono solo "<" / ">" iniziali e il "-" da solo (= non misurato) vale 0.
                # Decisione utente (opzione a): "<0.010" / ">0.050" -> si salva il limite dello strumento (0,010 / 0,050);
                # nella tabella restano visibili i valori originali con "<" e ">".
                clean_val = val_str.lstrip("<>").strip().replace(",", ".")
                if clean_val in ("-", ""):
                    clean_val = "0"
                try:
                    composition[col] = float(clean_val)
                except ValueError:
                    composition[col] = 0.0  
                    
        return df, composition
    except Exception as e:
        st.error(f"Error parsing spectrometer report: {e}")
        return None, None
###########################  END OF CHEMICAL COMPOSITION ##################

#########################################################################################################################################################

#########################################################################################################################################################
##############################################  APPLICATION NAVIGATION INITIALIZATION ###################################################################

if "current_page" not in st.session_state:
    st.session_state.current_page = "HOME"
if "selected_material" not in st.session_state:
    st.session_state.selected_material = None

# [CLAUDE FIX UI3] coil aperto nell'R&D Deck: selezione con callback e colore di evidenziazione del suo pulsante
RD_SELECTED_COLOR = "#FF4B4B"   # colore primario del tema Streamlit (lo stesso del passaggio del mouse)

def _select_rd_material(mat_id):
    """Callback del pulsante "Analyze & Process Data": imposta il coil aperto prima di ridisegnare la pagina."""
    st.session_state.selected_material = mat_id
if "active_family" not in st.session_state:
    st.session_state.active_family = "METALS"
if "experimental_curves" not in st.session_state:
    st.session_state.experimental_curves = {}
if "chemical_reports" not in st.session_state:
    st.session_state.chemical_reports = {}
################################################################################
# [CLAUDE NOTE B13] caricamento iniziale mantenuto per compatibilità: l'R&D Deck ora rilegge comunque i dati dal DB
if "curves_loaded_from_cloud" not in st.session_state:
    try:
        df_cloud_curves = conn.query("SELECT id, experimental_curves_json FROM materials WHERE experimental_curves_json IS NOT NULL;", ttl=0)
        
        for _, row in df_cloud_curves.iterrows():
            m_id = row.get("id")
            mech_json = row.get("experimental_curves_json")
            
            if isinstance(mech_json, str):   # [CLAUDE FIX C] json già importato in testa al file
                try:
                    mech_json = json.loads(mech_json)
                except Exception:
                    mech_json = {}
                    
            if mech_json and isinstance(mech_json, dict):
                st.session_state.experimental_curves[int(m_id)] = {
                    "strain": np.array(mech_json.get("strain", [])),
                    "stress_MPa": np.array(mech_json.get("stress_MPa", [])),
                    "sigy_MPa": mech_json.get("sigy_MPa"),
                    "uts_MPa": mech_json.get("uts_MPa"),
                    "E_GPa": mech_json.get("E_GPa"),
                    "elongation_pct": mech_json.get("elongation_pct"),
                    "avg_strain": np.array(mech_json.get("avg_strain", [])),
                    "avg_stress": np.array(mech_json.get("avg_stress", [])),
                    "eng_strain_clean": np.array(mech_json.get("eng_strain_clean", [])),
                    "eng_stress_clean": np.array(mech_json.get("eng_stress_clean", [])),
                    "deck": mech_json.get("deck")
                }
        st.session_state.curves_loaded_from_cloud = True
    except Exception as e:
        pass


if st.session_state.current_page == "HOME":
    #diminuisce lo spazio sopra il logo IMEVA in home page
    st.markdown("""
        <style>
            .block-container,
            [data-testid="stMainBlockContainer"] {
                padding-top: 3rem;
            }
        </style>
    """, unsafe_allow_html=True)
    
    logo_left, logo_mid, logo_right = st.columns([3, 1, 3])
    with logo_mid:
        if os.path.exists("imeva_logo.jpg"):
            st.image("imeva_logo.jpg", width=200)
        elif os.path.exists("imeva.jpg"):
            st.image("imeva.jpg", width=200)
            
    #st.markdown("<h1 style='text-align: center; color: #28A745; margin-top: -10px; margin-bottom: 0;'>Materials Hub</h1>", unsafe_allow_html=True)
    #st.markdown("<p style='text-align: center; font-weight: 600; margin-top: -10px; margin-bottom: 0.5;'>Select a material family and choose either the R&D Deck or Production Hub.</p>", unsafe_allow_html=True)
    #st.markdown("<p style='text-align: center; color: #666; font-style: italic; margin-top: -10px; margin-bottom: 0;'>Azienda leader nella produzione di barriere stradali — Benvenuti</p>", unsafe_allow_html=True)
    #st.write("---")
    st.markdown("<hr style='margin: 0.5rem 0;'>", unsafe_allow_html=True)

    # --- BANNER IMAGE (Centered and Compact) ---
    # [CLAUDE FIX HOME1] Le colonne vengono create SEMPRE (fuori dall'if): il titolo "Materials Hub" compare anche se
    # l'immagine road_2.png manca. Con i "with" fuori dall'if ma le colonne create dentro, senza immagine la pagina
    # andrebbe in errore (NameError: img_left_pad non definita). Solo l'immagine resta condizionata all'if.
    img_left_pad, img_center, img_right_pad = st.columns([2.5, 2, 2.5], vertical_alignment="center")
    if os.path.exists("road_2.png"):
        with img_center:
            st.image("road_2.png", width="stretch")
    with img_left_pad:
        st.markdown("<h2 style='text-align: center; color: #1E7E34;'>Materials Hub</h2>", unsafe_allow_html=True)
    with img_right_pad:
        st.markdown("<h2 style='text-align: center; color: #1E7E34;'>Materials Hub</h2>", unsafe_allow_html=True)
            
    #st.write("---")
    st.markdown("<hr style='margin: 0.5rem 0;'>", unsafe_allow_html=True)

    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown("### Metals Family")
        st.caption("Structural Steel, EN 10025-2 / EN 10149-2 compliance, tensile strain curves, and batch tracking.")   # [CLAUDE FIX HOME1] norme aggiornate (B16)
        box_rd, box_prod = st.columns(2)
        with box_rd:
            st.info("R&D Deck")
            if st.button("Open R&D", key="metals_rd_btn", width="stretch"):
                st.session_state.active_family = "METALS"
                st.session_state.current_page = "RD_DECK"
                st.rerun()
        with box_prod:
            st.success("Production Hub")
            if st.button("Open Prod", key="metals_prod_btn", width="stretch"):
                st.session_state.active_family = "METALS"
                st.session_state.current_page = "PROD_HUB"
                st.rerun()
        
        st.markdown("<div style='margin-top: 6px;'></div>", unsafe_allow_html=True)
        if st.button("Open Components Warehouse", key="metals_comp_btn", width="stretch"):   # [CLAUDE FIX HOME2] prima " Open Area Crush"; [HOME4] chiave prima "metals_crash_btn"
            st.session_state.active_family = "METALS"
            st.session_state.current_page = "COMP_WAREHOUSE"   # [CLAUDE FIX HOME4] prima "area_crush"
            st.rerun()

    with col2:
        st.markdown("### Polymers Family")
        st.caption("Viscoelastic/viscoplastic material models & extrusion quality tracking.")
        box_rd, box_prod = st.columns(2)
        with box_rd:
            st.info("R&D Deck")
            st.button("Locked", key="poly_rd_btn", disabled=True, width="stretch")
        with box_prod:
            st.success("Production Hub")
            st.button("Locked", key="poly_prod_btn", disabled=True, width="stretch")

    with col3:
        st.markdown("### Composites Family")
        st.caption("Orthotropic failure criteria, layups, & coupon production tracking.")
        box_rd, box_prod = st.columns(2)
        with box_rd:
            st.info("R&D Deck")
            st.button("Locked", key="comp_rd_btn", disabled=True, width="stretch")
        with box_prod:
            st.success("Production Hub")
            st.button("Locked", key="comp_prod_btn", disabled=True, width="stretch")

#########################################################################################################################################################


#########################################################################################################################################################
##############################################  R&D LABORATORY DECK PAGE ################################################################################

elif st.session_state.current_page == "RD_DECK":
    if st.button("← Return to Central Portal"):
        st.session_state.current_page = "HOME"
        st.session_state.selected_material = None
        st.rerun()
        
    family_name = st.session_state.active_family.title()
    # [CLAUDE FIX UI4] titolo più piccolo (st.header, come "Area Components Warehouse") e linea subito sotto il titolo
    # (prima st.title + st.write("---") con molto spazio in mezzo). Richiesta utente 02/12/2026.
    # [CLAUDE FIX UI7] sottotitoli delle sezioni R&D più piccoli (richiesta utente 14/12/2026): dopo UI4 il titolo di pagina è
    # st.header e i sottotitoli st.subheader avevano quasi la stessa grandezza. Ora le sezioni usano st.markdown("#### …"),
    # come "Enter 3 Tensile Test Samples" nel Production Hub; testi e icone invariati.
    st.header(f"{family_name} R&D Laboratory Deck")
    st.markdown("<hr style='margin: 0 0 1rem 0;'>", unsafe_allow_html=True)
    
    # [CLAUDE FIX A1] Prima: fetch_cloud_materials(family=...) -> caricava la query PROD (default hub_section="PROD").
    # Ora: sorgente dedicata "RD_DECK" = coil in produzione + coil in R&D (vedi fetch_cloud_materials).
    sq_rd_df = fetch_cloud_materials(hub_section="RD_DECK", family=st.session_state.active_family)
    
    if not sq_rd_df.empty:
        sq_rd_df['calc_weight_kg'] = sq_rd_df['rd_remaining_weight_kg'].fillna(sq_rd_df['coil_weight_kg'])
        sq_rd_df['calc_length_mm'] = sq_rd_df['rd_remaining_length_mm'].fillna(sq_rd_df['coil_length_mm'])
        sq_rd_df = sq_rd_df[sq_rd_df['calc_weight_kg'] > 0.001]

    combined_materials = {}
    if not sq_rd_df.empty:
        # Stesso ordinamento del Production Hub (per id); [CLAUDE FIX B8] ID # = id del database in entrambe le sezioni
        rd_storage_df = sq_rd_df.sort_values(by="id").reset_index(drop=True).copy()
        rd_storage_df['seq_id'] = rd_storage_df['id'].astype(int)   # [CLAUDE FIX B8] ID # = numero del coil nel database (colonna id): fisso, uguale in tutta l'app (prima: posizione nell'elenco, cambiava)
        
        # [CLAUDE FIX A1b] -------------------------------------------------------------------------------------
        # Prima: venivano nascosti TUTTI i coil senza Component Code il cui lotto_number coincideva con il lotto
        # di un qualsiasi coil con Component Code. Coil diversi dello stesso lotto (stessa colata) sparivano
        # dall'R&D Deck -> causa del numero ridotto di coil "Standby".
        # Ora: si nascondono solo i padri realmente splittati, riconosciuti tramite parent_id dei figli.
        # (I padri splittati hanno comunque peso residuo 0 e sono già esclusi dal filtro peso qui sopra.)
        split_parent_ids = set(
            pd.to_numeric(rd_storage_df['parent_id'], errors='coerce').dropna().astype(int).tolist()
        )
        rd_storage_df = rd_storage_df[~rd_storage_df['id'].astype(int).isin(split_parent_ids)]
        # [END CLAUDE FIX A1b] ---------------------------------------------------------------------------------
        
        for _, row in rd_storage_df.iterrows():
            mat_id = int(row['id'])
            seq_id = int(row['seq_id'])
            
            # [CLAUDE FIX B13] Il database è la fonte dei dati: a ogni apertura dell'R&D Deck curve dog-bone e analisi
            # chimica vengono rilette dalla riga del coil. Prima venivano caricate solo se assenti in sessione, quindi
            # dati aggiunti/modificati da un altro utente (o in un'altra scheda) comparivano solo dopo il riavvio.
            _curves = _curves_from_json(row.get('experimental_curves_json'))
            if _curves:
                st.session_state.experimental_curves[mat_id] = _curves
            else:
                st.session_state.experimental_curves.pop(mat_id, None)
            _chem = _chem_from_json(row.get('spectrometer_data_json'))
            if _chem:
                st.session_state.chemical_reports[mat_id] = _chem
            else:
                st.session_state.chemical_reports.pop(mat_id, None)

            grade_str = str(row['grade'])
            thick_val = float(row['thickness'])
            lotto_num = row.get('lotto_number')
            lotto_fig = row.get('lotto_figlio')
            
            if pd.notna(lotto_num) and pd.notna(lotto_fig) and str(lotto_fig) != "None" and str(lotto_fig) != "":
                lotto_str = f"{lotto_num} → {lotto_fig}"
            elif pd.notna(lotto_fig) and str(lotto_fig) != "None" and str(lotto_fig) != "":
                lotto_str = str(lotto_fig)
            elif pd.notna(lotto_num) and str(lotto_num) != "None" and str(lotto_num) != "":
                lotto_str = str(lotto_num)
            else:
                lotto_str = "N/A"

            cert_sy = float(row['yield_mpa'] or 0.0)
            cert_sf = float(row['uts_mpa'] or 0.0)
            # [CLAUDE FIX A1b] Allungamento da certificato: prima non veniva letto e il filtro lo vedeva sempre = 0.
            cert_el = float(row['elongation_pct']) if pd.notna(row.get('elongation_pct')) else 0.0
            
            c_weight = float(row.get('coil_weight_kg') or 0.0)
            c_length = float(row.get('coil_length_mm') or 0.0)
            rd_rem_weight = float(row.get('rd_remaining_weight_kg') if pd.notna(row.get('rd_remaining_weight_kg')) else c_weight)
            rd_rem_length = float(row.get('rd_remaining_length_mm') if pd.notna(row.get('rd_remaining_length_mm')) else c_length)
            rd_notes_val = str(row.get('rd_notes') or "")
            
            # [CLAUDE FIX A1] Posizione del coil: "in R&D" oppure "in produzione". Serve al filtro "Filter by Status".
            # [CLAUDE FIX B9] posizione da _is_in_rd (hub_section); stato come codice QS_* (scritta: QS_LABELS)
            in_rd = _is_in_rd(row)
            is_promoted = in_rd
            q_status = _qs_code(row.get('quality_status'))
            
            # [CLAUDE FIX A6] Valori di laboratorio mostrati in R&D = medie delle 3 prove di trazione della
            # Quality Verification. Lettura con _safe_num: un valore mancante non manda più in errore la pagina.
            # [CLAUDE FIX LAB1] Decisione utente 01/12/2026: i dati di laboratorio provengono SEMPRE e SOLO dalle prove
            # inserite nel Production Hub, box "Enter 3 Tensile Test Samples". Prima, se mancavano, venivano usati i
            # risultati delle curve dog-bone CSV (snervamento/rottura/A% stimati, vedi B15). Le curve dog-bone restano
            # visibili nella loro sezione del dettaglio coil e nel grafico, ma non sono più i valori "Lab".
            lab_y = _safe_num(row.get('lab_yield_avg_mpa'), None)
            lab_u = _safe_num(row.get('lab_uts_avg_mpa'), None)
            lab_e = _safe_num(row.get('lab_elong_avg_pct'), None)
            lab_source = "Prove di trazione (Quality Verification)" if lab_y is not None else None
            lab_sy = f"{lab_y:.0f}" if lab_y is not None else "-"
            lab_sf = f"{lab_u:.0f}" if lab_u is not None else "-"

            # [CLAUDE FIX EL1] anche l'allungamento A% (certificato e laboratorio)
            lab_se = _elong_txt(lab_e)   # [CLAUDE FIX LAB1] tolto il "≈" (niente più valori stimati dalle curve dog-bone)
            display_label = (
                f"{grade_str}-SP{thick_val:.1f}-{lotto_str} (ID #{seq_id}) "
                f"[Cert: {cert_sy:.0f}, {cert_sf:.0f}, {_elong_txt(cert_el)} | Lab: {lab_sy}, {lab_sf}, {lab_se}]"
            )
            
            combined_materials[mat_id] = {
                "id": mat_id,
                "seq_id": seq_id,
                "display_name": display_label,
                "title_prefix": f"{grade_str}-SP{thick_val:.1f}-{lotto_str} (ID #{seq_id})",   # [CLAUDE FIX LR1] per il titolo colorato
                "grade": grade_str,
                "thickness": thick_val,
                "cert_yield_MPa": cert_sy,
                "cert_uts_MPa": cert_sf,
                "cert_elong_pct": cert_el,          # [CLAUDE FIX A1b] allungamento da certificato
                "lab_yield_MPa": lab_y,             # [CLAUDE FIX A6] valori di laboratorio (None se assenti)
                "lab_uts_MPa": lab_u,
                "lab_elong_pct": lab_e,
                "lab_source": lab_source,
                "lab_tensile": _lab_tests_from_json(row.get('lab_tensile_json')),
                "lotto": lotto_str,
                "coil_weight_kg": c_weight,
                "coil_length_mm": c_length,
                "rd_remaining_weight_kg": rd_rem_weight,
                "rd_remaining_length_mm": rd_rem_length,
                "rd_notes": rd_notes_val,
                "quality_status": q_status,
                "is_promoted": is_promoted,
                "in_rd": in_rd,                     # [CLAUDE FIX A1] True = coil in R&D, False = coil in produzione
                "datasheet": row['datasheet'] if pd.notna(row['datasheet']) else None
            }


    st.sidebar.markdown("Property Filters")
    
    # [CLAUDE FIX B9] voci del filtro in italiano, collegate ai codici di stato (stesso significato di A1)
    FILTER_ALL = "Tutti"
    FILTER_PENDING = QS_LABELS[QS_PENDING]                  # in produzione, non ancora verificati
    FILTER_RD = "🔬 R&D"                                     # coil in R&D
    FILTER_VERIFIED = "✅ Verificati (anche con riserva)"    # in produzione, verificati o verificati con riserva
    filter_status = st.sidebar.selectbox(
        "Filter by Status", 
        [FILTER_ALL, FILTER_PENDING, FILTER_RD, FILTER_VERIFIED],
        index=0
    )

    st.sidebar.write("---")

    available_grades = sorted(list(set(info["grade"] for info in combined_materials.values()))) if combined_materials else ["All"]
    filter_grade = st.sidebar.selectbox("Steel Class / Grade", ["All"] + available_grades)

    st.sidebar.write("---")

    # [CLAUDE FIX B11] ---------------------------------------------------------------------------------------------
    # Prima: checkbox + casella numerica 1–20 mm. Uno spessore fuori da quei limiti faceva andare in errore la pagina
    # e si poteva digitare uno spessore inesistente (nessun risultato). Ora si sceglie da un elenco degli spessori
    # realmente presenti nei coil mostrati; si possono selezionare più spessori. Nessuna selezione = tutti.
    st.sidebar.markdown("Thickness")
    available_thicknesses = sorted({
        round(float(meta.get("thickness")), 2) for meta in combined_materials.values()
        if meta.get("thickness") is not None and not np.isnan(float(meta.get("thickness")))
    })
    selected_thicknesses = st.sidebar.multiselect(
        "Nominal Thickness [mm]",
        options=available_thicknesses,
        default=[],
        format_func=lambda t: f"{t:.2f} mm",
        placeholder="All thicknesses",
        key="rd_thickness_filter"
    )
    enable_thick_filter = len(selected_thicknesses) > 0
    # [END CLAUDE FIX B11] -----------------------------------------------------------------------------------------

    st.sidebar.write("---")

    with st.sidebar.expander("Supplier Cert. or/& Laboratory", expanded=True):
        cert_status_filter = st.radio( 
            "Select Data mode",
            ["All Batches", "Supplier Cert.", "Laboratory"]
        )

    with st.sidebar.expander("Mech. prop", expanded=True):
        min_yield, max_yield = st.slider(
            "Yield Strength Range (σ_yield) [MPa]", 
            min_value=100.0, max_value=1000.0, value=(100.0, 1000.0), step=10.0
        )
        min_uts, max_uts = st.slider(
            "Tensile Strength Range (σ_uts) [MPa]", 
            min_value=100.0, max_value=1200.0, value=(100.0, 1200.0), step=10.0
        )
        min_elong, max_elong = st.slider(
            "Elongation Range [%]",
            min_value=0.0, max_value=50.0, value=(0.0, 50.0), step=0.5
        )

    
    # [CLAUDE FIX A1b] Gli slider meccanici filtrano SOLO se l'utente li sposta dai valori di default.
    # Prima i coil con valori di certificato mancanti (0) venivano esclusi in silenzio (min slider = 100 MPa).
    yield_filter_on = (min_yield, max_yield) != (100.0, 1000.0)
    uts_filter_on = (min_uts, max_uts) != (100.0, 1200.0)
    elong_filter_on = (min_elong, max_elong) != (0.0, 50.0)
    excluded_log = []   # [CLAUDE FIX A1b] (nome coil, motivo esclusione) -> mostrato nell'expander diagnostico

    filtered_materials = {}
    for mat_id, metadata in combined_materials.items():
        grade_match = (filter_grade == "All" or metadata.get("grade") == filter_grade)
        
        qs = _qs_code(metadata.get("quality_status"))   # [CLAUDE FIX B9] codice di stato
        raw_st = QS_LABELS[qs]                           # scritta usata nei motivi di esclusione
        # [CLAUDE FIX A1] ---------------------------------------------------------------------------------------
        # Nuova logica "Filter by Status":
        #   Tutti                            -> tutti i coil (produzione + R&D) TRANNE i non conformi
        #   🟢 In attesa                      -> coil IN PRODUZIONE non ancora verificati (PENDING)
        #   ✅ Verificati (anche con riserva) -> coil IN PRODUZIONE VERIFIED o CONDITIONAL
        #   🔬 R&D                            -> coil IN R&D (promossi / splittati)
        # I non conformi (REJECTED) non sono mai mostrati in R&D Deck.
        in_rd = metadata.get("in_rd", False)
        is_non_compliant = (qs == QS_REJECTED)                    # [CLAUDE FIX B9] confronto sui codici
        is_verified = qs in (QS_VERIFIED, QS_CONDITIONAL)
        is_standby = (qs == QS_PENDING)

        if is_non_compliant:
            status_match = False
        elif filter_status == FILTER_ALL:
            status_match = True
        elif filter_status == FILTER_PENDING:
            status_match = (not in_rd) and is_standby
        elif filter_status == FILTER_VERIFIED:
            status_match = (not in_rd) and is_verified
        elif filter_status == FILTER_RD:
            status_match = in_rd
        else:
            status_match = True
        # [END CLAUDE FIX A1] -----------------------------------------------------------------------------------

        thick_val = metadata.get("thickness", 0)
        # [CLAUDE FIX B11] il coil passa se il suo spessore è uno di quelli selezionati
        thickness_match = True if not enable_thick_filter else any(abs(float(thick_val) - t) <= 0.005 for t in selected_thicknesses)
        
        if cert_status_filter == "Supplier Cert.":
            active_yield = metadata.get("cert_yield_MPa", 0)
            active_uts = metadata.get("cert_uts_MPa", 0)
            active_elong = metadata.get("cert_elong_pct", 0)      # [CLAUDE FIX A1b] prima: "elongation_pct" (chiave inesistente -> 0)
            # [CLAUDE FIX CF1] Prima cert_match era sempre True: con "Supplier Cert." comparivano anche i coil senza
            # certificato. Ora vengono mostrati solo i coil con il file del certificato caricato (certificate_url,
            # letto come "datasheet"); i figli dello split ereditano il certificato del padre.
            cert_match = bool(str(metadata.get("datasheet") or "").strip())
        elif cert_status_filter == "Laboratory":
            # [CLAUDE FIX A6] usa i valori di laboratorio calcolati sopra; sono mostrati solo i coil che li hanno.
            # [CLAUDE FIX LAB1] valori solo dalle prove di trazione del Production Hub (non più dalle curve dog-bone).
            active_yield = metadata.get("lab_yield_MPa") or 0.0
            active_uts = metadata.get("lab_uts_MPa") or 0.0
            active_elong = metadata.get("lab_elong_pct") or 0.0
            cert_match = metadata.get("lab_yield_MPa") is not None
        else: 
            active_yield = metadata.get("sigy_MPa", metadata.get("cert_yield_MPa", 0))
            active_uts = metadata.get("uts_MPa", metadata.get("cert_uts_MPa", 0))
            active_elong = metadata.get("cert_elong_pct", 0)      # [CLAUDE FIX A1b] prima: "elongation_pct" (chiave inesistente -> 0)
            cert_match = True

        # [CLAUDE FIX A1b] range applicati solo se attivati dall'utente (vedi sopra)
        yield_match = (not yield_filter_on) or (min_yield <= active_yield <= max_yield)
        uts_match = (not uts_filter_on) or (min_uts <= active_uts <= max_uts)
        elong_match = (not elong_filter_on) or (min_elong <= active_elong <= max_elong)

        if grade_match and status_match and thickness_match and yield_match and uts_match and elong_match and cert_match:
            filtered_materials[mat_id] = metadata
        else:
            # [CLAUDE FIX A1b] registra il primo motivo di esclusione (diagnostica per l'utente)
            if is_non_compliant:
                reason = "Non conforme (prova di laboratorio)"
            elif not status_match:
                reason = "Filtro stato (" + ("in R&D" if in_rd else "in produzione") + f", stato: {raw_st or 'vuoto'})"
            elif not grade_match:
                reason = "Filtro grade"
            elif not thickness_match:
                reason = "Filtro spessore"
            elif not cert_match:
                # [CLAUDE FIX CF1] motivo coerente con la modalità scelta
                reason = "Nessun certificato caricato" if cert_status_filter == "Supplier Cert." else "Nessun dato di laboratorio"
            else:
                reason = "Filtro proprietà meccaniche (yield / UTS / allungamento)"
            excluded_log.append((metadata.get("display_name", str(mat_id)), reason))

    main_col, chart_col = st.columns([1, 1])

    with main_col:
        st.markdown("#### Available Inventory & Promoted Batches")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
        st.caption("Format: `[Cert: YS, UTS, A% | Lab: YS, UTS, A%]`")   # [CLAUDE FIX UI1] aggiunto A% (EL1)
        # [CLAUDE FIX A1b] Riepilogo: quanti coil sono mostrati e perché gli altri sono esclusi
        st.caption(f"Coil mostrati: **{len(filtered_materials)}** su **{len(combined_materials)}** disponibili (peso residuo > 0).")
        if excluded_log:
            with st.expander(f"🔎 Coil esclusi dai filtri ({len(excluded_log)})", expanded=False):
                st.dataframe(
                    pd.DataFrame(excluded_log, columns=["Coil", "Motivo esclusione"]),
                    width="stretch", hide_index=True
                )
        if not combined_materials:
            st.info("No materials found in the database yet.")
        elif not filtered_materials:
            st.warning("No materials match the current sidebar filter limits.")
        else:
            for mat_id, info in filtered_materials.items():
                
                rem_len = info["rd_remaining_length_mm"]
                rem_weight = info["rd_remaining_weight_kg"]
                inv_badge = "🟢 Available" if rem_len > 10.0 else "🔴 Low Stock"
                # [CLAUDE FIX A1b] Prima il badge "❌ Non-Compliant" indicava SOLO che lo yield del certificato è sotto
                # il minimo EN 10025 (get_en10025_limits) e veniva confuso con lo stato "Non conforme" di laboratorio.
                # Ora i due concetti sono separati: "Quality" = esito prove lab, "Cert vs EN" = controllo certificato.
                # [CLAUDE FIX B16] confronto certificato vs norma (EN 10025-2 / EN 10149-2): ReH min e intervallo Rm
                status_badge = cert_vs_en_badge(info["grade"], info["thickness"], info["cert_yield_MPa"], info["cert_uts_MPa"])
                location_badge = "🔬 In R&D" if info.get("in_rd") else "🏭 In Produzione"
                st.markdown(
                    f"**Status:** {_qs_label(info.get('quality_status'))} | {location_badge} | **Cert vs EN:** {status_badge} | "
                    f"{inv_badge} | **Stock:** {rem_weight/1000.0:.2f} TON / W {rem_len:.1f} mm"   # [CLAUDE FIX W1] W = larghezza; [CLAUDE FIX UI12] peso con 2 decimali (prima 1)
                )
                
                # [CLAUDE FIX UI1] Layout card (richiesta utente 01/12/2026): a sinistra il titolo su due righe, a destra
                # i pulsanti "View Cert" e "Un-promote" incolonnati uno sotto l'altro, della stessa larghezza.
                # Prima "View Cert" era accanto al titolo e "Un-promote" in una colonna separata.
                card_col1, card_col2 = st.columns([2.6, 1])   # [CLAUDE FIX UI1] colonna pulsanti un po' più larga
                with card_col1:
                    # [CLAUDE FIX LR1] titolo con i valori di laboratorio inferiori al certificato in rosso (▼)
                    st.markdown(_card_title_html(info), unsafe_allow_html=True)
                    if _lab_is_low(info.get("lab_yield_MPa"), info.get("cert_yield_MPa")) or \
                       _lab_is_low(info.get("lab_uts_MPa"), info.get("cert_uts_MPa")) or \
                       _lab_is_low(info.get("lab_elong_pct"), info.get("cert_elong_pct")):   # [CLAUDE FIX EL1] anche A%
                        st.caption(f":red[▼ valore di laboratorio inferiore al certificato] — {info.get('lab_source') or ''}")

                with card_col2:
                    cert_url = info.get("datasheet")
                    if cert_url:
                        if st.button("🔍 View Cert", key=f"btn_cert_{mat_id}", width="stretch"):
                            show_cert_modal(info['display_name'], cert_url, info)
                    else:
                        st.markdown("*(No Cert)*")
                    if info.get("in_rd"):   # [CLAUDE FIX B9] posizione da hub_section
                        # [CLAUDE FIX B12] il testo di aiuto chiarisce che i dati di laboratorio vengono conservati
                        if st.button("↩️ Un-promote", key=f"demote_rd_{mat_id}", width="stretch", help="Send back to Production Hub (laboratory data are kept)"):
                            demote_cloud_material(mat_id)
                            st.toast("Material un-promoted and sent back to Production!")
                            st.rerun()
                    else:
                        st.markdown("*(In Production)*")

                # [CLAUDE FIX UI3] Il pulsante del coil aperto resta evidenziato con lo stesso colore del passaggio del
                # mouse (bordo e testo rossi, colore primario del tema #FF4B4B); cliccando il pulsante di un altro coil
                # l'evidenziazione passa a quello. La selezione è fatta con on_click (eseguito prima di ridisegnare la
                # pagina): prima veniva impostata dopo il disegno del pulsante, quindi l'evidenziazione sarebbe
                # comparsa solo all'interazione successiva.
                if st.session_state.get("selected_material") == mat_id:
                    st.markdown(f"<style>.st-key-btn_{mat_id} button {{border-color:{RD_SELECTED_COLOR};"
                                f"color:{RD_SELECTED_COLOR};}}</style>", unsafe_allow_html=True)
                st.button(f"Analyze & Process Data", key=f"btn_{mat_id}", width="stretch",
                          on_click=_select_rd_material, args=(mat_id,))
                
                st.divider()

    with chart_col:
        st.markdown("#### Inventory Properties Group Overview")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
        if filtered_materials:
            # [CLAUDE FIX UI2] sotto il grafico solo l'ID del coil (prima: nome completo con grade, lotto e valori
            # [Cert | Lab], illeggibile e sovrapposto). L'ID è lo stesso delle card (B8).
            batches = [f"ID #{info['seq_id']}" for info in filtered_materials.values()]
            yields = [info["cert_yield_MPa"] for info in filtered_materials.values()]
            utss = [info["cert_uts_MPa"] for info in filtered_materials.values()]

            x = np.arange(len(batches))
            width = 0.35

            fig_bar, ax_bar = plt.subplots(figsize=(6, 3.8))
            rects1 = ax_bar.bar(x - width/2, yields, width, label='σ_yield (MPa)', color='#1E3A8A')
            rects2 = ax_bar.bar(x + width/2, utss, width, label='σ_uts / failure (MPa)', color='#D97706')

            ax_bar.set_ylabel('Stress [MPa]')
            ax_bar.set_title('Strength Properties Comparison')
            ax_bar.set_xticks(x)
            # [CLAUDE FIX UI2] etichette diritte; inclinate solo con molti coil
            ax_bar.set_xticklabels(batches, rotation=0 if len(batches) <= 10 else 45,
                                   ha='center' if len(batches) <= 10 else 'right', fontsize=8)
            # [CLAUDE FIX UI2] legenda sotto il grafico (prima copriva le prime barre) e spazio sopra le barre per i valori
            ax_bar.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12 if len(batches) <= 10 else -0.25),
                          ncol=2, fontsize=8, frameon=False)
            ax_bar.set_ylim(0, max([v for v in yields + utss if v] or [1]) * 1.15)
            ax_bar.grid(axis='y', linestyle=':', alpha=0.7)
            
            ax_bar.bar_label(rects1, padding=3, fmt='%.0f')
            ax_bar.bar_label(rects2, padding=3, fmt='%.0f')

            fig_bar.tight_layout()
            st.pyplot(fig_bar)
            plt.close(fig_bar)   # [CLAUDE FIX UI2] libera la memoria del grafico (come OV1)
            
            st.markdown("#### 📈 Multi-Material Comparative Curves")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
            # [CLAUDE FIX OV1] ---------------------------------------------------------------------------------------
            # PROBLEMA (segnalato dall'utente): il grafico "Experimental Stress-Strain Overlay" disegnava SEMPRE le
            # curve di tutti i coil filtrati che hanno dati dog-bone, senza legame con il coil scelto con
            # "Analyze & Process Data". Scegliendo un coil senza curve restavano visibili solo quelle del coil
            # precedente, che sembravano riferite al nuovo acciaio.
            # SOLUZIONE:
            #   - se è selezionato un coil, il grafico mostra la SUA curva (linea spessa) e il titolo riporta il coil;
            #     se il coil non ha curve compare un avviso esplicito;
            #   - il confronto con gli altri coil filtrati è facoltativo (casella "Confronta…", curve sottili grigie);
            #   - se nessun coil è selezionato il grafico resta il confronto di tutti i coil filtrati (come prima).
            sel_id = st.session_state.get("selected_material")
            sel_info = filtered_materials.get(sel_id) if sel_id is not None else None
            if sel_id is not None and sel_info is None and sel_id in combined_materials:
                st.caption("ℹ️ Il coil selezionato non rientra nei filtri attuali della barra laterale.")
            compare_others = True
            if sel_info is not None:
                compare_others = st.checkbox("Confronta con gli altri coil filtrati", value=False, key="overlay_compare_others")

            fig_comp, ax_comp = plt.subplots(figsize=(6, 3.8))
            curves_plotted = 0
            sel_has_curve = False

            for mat_id, info in filtered_materials.items():
                if mat_id not in st.session_state.experimental_curves:
                    continue
                exp = st.session_state.experimental_curves[mat_id]
                lot_name = info.get('lotto') or 'N/A'
                if sel_info is not None and mat_id == sel_id:
                    ax_comp.plot(exp["strain"], exp["stress_MPa"], label=f"▶ ID #{info['seq_id']} - Lot: {lot_name}",
                                 lw=3, color="#C62828", zorder=5)
                    sel_has_curve = True
                    curves_plotted += 1
                elif sel_info is None:
                    ax_comp.plot(exp["strain"], exp["stress_MPa"], label=f"ID #{info['seq_id']} - Lot: {lot_name}", lw=2)
                    curves_plotted += 1
                elif compare_others:
                    ax_comp.plot(exp["strain"], exp["stress_MPa"], label=f"ID #{info['seq_id']} - Lot: {lot_name}",
                                 lw=1, color="#9E9E9E", alpha=0.8)
                    curves_plotted += 1

            if sel_info is not None and not sel_has_curve:
                st.warning(f"Il coil selezionato (ID #{sel_info['seq_id']} - Lot: {sel_info.get('lotto') or 'N/A'}) non ha ancora "
                           "curve dog-bone: caricale nella sezione 'Dog Bone Tensile Test CSV Processing' qui sotto.")

            if curves_plotted > 0:
                ax_comp.set_xlabel("Strain [-]")
                ax_comp.set_ylabel("Stress [MPa]")
                if sel_info is not None:
                    ax_comp.set_title(f"Experimental Stress-Strain — ID #{sel_info['seq_id']}" + (" vs filtered coils" if compare_others else ""))
                else:
                    ax_comp.set_title("Experimental Stress-Strain Overlay (all filtered coils)")
                ax_comp.grid(True, linestyle=":")
                ax_comp.legend(fontsize=7)
                fig_comp.tight_layout()
                st.pyplot(fig_comp)
            elif sel_info is None:
                st.info("Click 'Analyze & Process Data' below to upload CSV dog bone tests for curve plotting.")
            plt.close(fig_comp)   # libera la memoria del grafico (prima le figure restavano aperte)
            # [END CLAUDE FIX OV1] -------------------------------------------------------------------------------------
        else:
            st.caption("Awaiting inventory entries to generate strength comparison bars.")

   
    selected_mat_id = st.session_state.get("selected_material")
    if selected_mat_id and selected_mat_id in combined_materials:
        mat_info = combined_materials[selected_mat_id]
        mat_id = mat_info["id"]
        
        st.write("---")
        # [CLAUDE FIX UI7] intestazione della scheda del coil: prima st.header (grande come il titolo di pagina e su due righe),
        # ora "###": più piccola del titolo di pagina e più grande delle sezioni "####" che contiene.
        st.markdown(f"### 📊 Detailed Review Deck: {mat_info['display_name']}")
        
        props_col, action_col = st.columns([1, 1])
        
        with props_col:
            st.markdown("#### 📜 Material Mill Certificate Parameters")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
            st.write(f"**Structural Grade:** {mat_info['grade']}")
            st.write(f"**Nominal Thickness:** {mat_info['thickness']} mm")
            st.write(f"**Lotto :** {mat_info.get('lotto') or 'N/A'}")
            st.write(f"**Yield Stress ($R_e$):** {mat_info['cert_yield_MPa']} MPa")
            st.write(f"**Tensile Stress ($R_m$):** {mat_info['cert_uts_MPa']} MPa")
            st.write(f"**Elongation ($A$):** {_elong_txt(mat_info.get('cert_elong_pct'))}")   # [CLAUDE FIX EL1]

            # [CLAUDE FIX A6] prove di trazione salvate dalla Quality Verification (ereditate dal padre se coil figlio)
            st.markdown("---")
            st.markdown("#### 🧪 Laboratory Tensile Tests")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
            _lab = mat_info.get("lab_tensile") or {}
            if _lab.get("tests"):
                _rows = [{"Prova": f"Test {i+1}", "Yield [MPa]": t.get("yield_mpa"), "UTS [MPa]": t.get("uts_mpa"), "A [%]": t.get("elong_pct")}
                         for i, t in enumerate(_lab["tests"])]
                _avg = _lab.get("avg", {})
                _rows.append({"Prova": "Media", "Yield [MPa]": _avg.get("yield_mpa"), "UTS [MPa]": _avg.get("uts_mpa"), "A [%]": _avg.get("elong_pct")})
                # [CLAUDE FIX LR1] riga di riferimento del certificato + valori di laboratorio inferiori in rosso
                _cert_ref = {"Yield [MPa]": mat_info.get("cert_yield_MPa"), "UTS [MPa]": mat_info.get("cert_uts_MPa"),
                             "A [%]": mat_info.get("cert_elong_pct")}
                _rows.append({"Prova": "Certificato", **_cert_ref})
                _df_lab = pd.DataFrame(_rows)
                def _style_lab_row(r):
                    if r["Prova"] == "Certificato":
                        return ["font-style: italic; color: #555;"] * len(r)
                    return ["" if c == "Prova" or not _lab_is_low(r[c], _cert_ref.get(c))
                            else f"color: {LAB_LOW_COLOR}; font-weight: 700;" for c in r.index]
                st.dataframe(_df_lab.style.apply(_style_lab_row, axis=1).format(precision=1),
                             width="stretch", hide_index=True)
                st.caption(f"Esito: {_lab.get('result', '-')} | Data verifica: {_lab.get('date', '-')} | "
                           f"in rosso: valori di laboratorio inferiori al certificato")
            else:
                st.info("Nessuna prova di trazione salvata per questo coil (Production Hub → Quality Verification Hub).")

            st.markdown("---")
            st.markdown("#### Log Material Usage")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
            
            init_w = float(mat_info.get("coil_weight_kg") or 0.0)
            init_l = float(mat_info.get("coil_length_mm") or 0.0)
            
            raw_rem_w = mat_info.get("rd_remaining_weight_kg")
            raw_rem_l = mat_info.get("rd_remaining_length_mm")
            
            curr_rem_w = float(raw_rem_w) if raw_rem_w is not None else init_w
            curr_rem_l = float(raw_rem_l) if raw_rem_l is not None else init_l

            if curr_rem_w <= 0.001:
                curr_rem_w = 0.0
            if curr_rem_l <= 0.01:
                curr_rem_l = 0.0

            rd_notes_val = mat_info.get("rd_notes")

            # [CLAUDE FIX UI12] pesi "Remaining Stock" e "Original Baseline" con 2 decimali (prima 3), come nel resto dell'app
            st.markdown(f"""
            **Remaining Stock:** **{curr_rem_w/ 1000.0:.2f} TON** / Width **{curr_rem_l:.1f} mm**  
            *(Original Baseline: {init_w / 1000.0:.2f} TON / Width {init_l:.1f} mm)*  
            📝**Notes / Log History:** {rd_notes_val if rd_notes_val else "No cuts logged yet."}
            """)

            with st.form(key=f"rd_tracker_form_{mat_id}"):
                # [CLAUDE FIX W1] Rimosso il campo "Length Used [mm]": il campo dimensionale del coil è la LARGHEZZA,
                # che non diminuisce quando si consuma materiale (si consuma lunghezza di nastro = peso).
                # Si scala quindi solo il peso; la larghezza resta invariata (length_consumed = 0).
                weight_consumed_ton = st.number_input("Weight Used [TON]", value=0.0, step=0.1, format="%.2f")   # [CLAUDE FIX UI12] peso con 2 decimali (prima %.3f)
                length_consumed = 0.0
                
                usage_notes = st.text_input("Usage Purpose / Notes", value="")
                
                if st.form_submit_button("📉 Deduct & Update Inventory", width="stretch"):
                    try:
                        log_material_consumption(
                            material_id=mat_id,
                            weight_used_kg=weight_consumed_ton * 1000.0,
                            length_used_mm=length_consumed,
                            notes=usage_notes
                        )
                        st.success("Material usage logged and inventory deducted successfully!")
                        st.cache_data.clear()
                        st.rerun()
                    except Exception as e:
                        st.error(f"Failed to record consumption: {e}")

            st.markdown("---")
            st.markdown("#### 🔬 Chemical Composition Analysis")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)

            # --- FIX: Synchronize session state report with the currently selected material ---
            if "chemical_reports" not in st.session_state:
                st.session_state.chemical_reports = {}

            if mat_id not in st.session_state.chemical_reports:
                saved_spec_json = mat_info.get("spectrometer_data_json")
                if saved_spec_json:
                    # [CLAUDE FIX B14b] stessa conversione di _chem_from_json (nomi colonna e ordine ripristinati)
                    _chem_saved = _chem_from_json(saved_spec_json)
                    if _chem_saved:
                        st.session_state.chemical_reports[mat_id] = _chem_saved
            # ------------------------------------------------------------------------------

            uploaded_spec = st.file_uploader("Upload Spectrometer Report (Excel/CSV)", type=["xlsx", "csv"], key=f"spec_{mat_id}")
        
        with props_col:   # [CLAUDE FIX B14] blocco spostato nella colonna sinistra
            # [CLAUDE FIX B14] ---------------------------------------------------------------------------------------
            # 1) Prima il file rimasto nel campo di caricamento veniva rielaborato e RISALVATO nel database a ogni
            #    interazione con la pagina (toast ripetuto, scritture inutili). Ora si salva una sola volta per file:
            #    nome + dimensione del file già salvato sono memorizzati in sessione (spec_saved_sig_<id>).
            # 2) Prima questo blocco era fuori dalla colonna sinistra (props_col) e veniva disegnato a tutta larghezza
            #    sotto le colonne. Ora è dentro props_col, sotto il titolo "Chemical Composition Analysis".
            spec_sig = (uploaded_spec.name, uploaded_spec.size) if uploaded_spec is not None else None
            if uploaded_spec is not None and st.session_state.get(f"spec_saved_sig_{mat_id}") != spec_sig:
                df_spec, comp_dict = parse_metal_power_excel(uploaded_spec)
                if comp_dict is not None:
                    st.session_state.chemical_reports[mat_id] = {"df": df_spec, "comp": comp_dict}
                
                    temp_numeric = {
                        k.replace(" (%)", ""): v for k, v in comp_dict.items() 
                        if isinstance(v, (int, float)) and "Fe" not in k
                    }
                
                    try:
                        c_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "C"), 0.0)
                        mn_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "MN"), 0.0)
                        cr_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "CR"), 0.0)
                        mo_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "MO"), 0.0)
                        v_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "V"), 0.0)
                        ni_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "NI"), 0.0)
                        cu_v = next((v for k, v in temp_numeric.items() if k.strip().upper() == "CU"), 0.0)
                        calc_cev = float(c_v) + float(mn_v)/6.0 + (float(cr_v)+float(mo_v)+float(v_v))/5.0 + (float(ni_v)+float(cu_v))/15.0
                    except Exception:
                        calc_cev = 0.0

                    try:
                        df_json_records = df_spec.to_dict(orient="records") if df_spec is not None else []
                        # [CLAUDE FIX B14b] "columns" = ordine originale delle colonne (il database lo perderebbe)
                        spec_payload = json.dumps({"df_records": df_json_records, "comp": comp_dict,
                                                   "columns": list(df_spec.columns) if df_spec is not None else []})
                    
                        c_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "C"), 0.0)
                        si_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "SI"), 0.0)
                        mn_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "MN"), 0.0)
                        p_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "P"), 0.0)
                        s_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "S"), 0.0)
                        cr_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "CR"), 0.0)
                        mo_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "MO"), 0.0)
                        ni_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "NI"), 0.0)
                        cu_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "CU"), 0.0)
                        al_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "AL"), 0.0)
                        as_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "AS"), 0.0)
                        nb_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "NB"), 0.0)
                        sn_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "SN"), 0.0)
                        ti_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "TI"), 0.0)
                        w_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "W"), 0.0)
                        b_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "B"), 0.0)
                        co_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "CO"), 0.0)
                        pb_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "PB"), 0.0)
                        v_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "V"), 0.0)
                        zn_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "ZN"), 0.0)
                        mg_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "MG"), 0.0)
                        ce_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "CE"), 0.0)
                        la_val_db = next((v for k, v in temp_numeric.items() if k.strip().upper() == "LA"), 0.0)

                        with conn.session as s:
                            s.execute(
                                text("""
                                    UPDATE materials SET 
                                        carbon_equivalent_cev = :cev,
                                        c_pct = :c, si_pct = :si, mn_pct = :mn, p_pct = :p, s_pct = :s,
                                        cr_pct = :cr, mo_pct = :mo, ni_pct = :ni, cu_pct = :cu, al_pct = :al,
                                        as_pct = :as, nb_pct = :nb, sn_pct = :sn, ti_pct = :ti, w_pct = :w,
                                        b_pct = :b, co_pct = :co, pb_pct = :pb, v_pct = :v, zn_pct = :zn,
                                        mg_pct = :mg, ce_pct = :ce, la_pct = :la,
                                        spectrometer_data_json = :spec_json
                                    WHERE id = :id
                                """),
                                params={
                                    "cev": float(calc_cev),
                                    "c": float(c_val_db), "si": float(si_val_db), "mn": float(mn_val_db),
                                    "p": float(p_val_db), "s": float(s_val_db), "cr": float(cr_val_db),
                                    "mo": float(mo_val_db), "ni": float(ni_val_db), "cu": float(cu_val_db),
                                    "al": float(al_val_db), "as": float(as_val_db), "nb": float(nb_val_db),
                                    "sn": float(sn_val_db), "ti": float(ti_val_db), "w": float(w_val_db),
                                    "b": float(b_val_db), "co": float(co_val_db), "pb": float(pb_val_db),
                                    "v": float(v_val_db), "zn": float(zn_val_db), "mg": float(mg_val_db),
                                    "ce": float(ce_val_db), "la": float(la_val_db),
                                    "spec_json": spec_payload,
                                    "id": int(mat_id)
                                }
                            )
                            s.commit()
                        st.toast("Spectrometer analysis saved to cloud via SQL!", icon="☁️")
                        st.session_state[f"spec_saved_sig_{mat_id}"] = spec_sig   # [CLAUDE FIX B14] file già salvato
                    except Exception as db_err:
                        st.warning(f"Cloud sync error: {db_err}")
        
            if mat_id in st.session_state.chemical_reports:
                saved_spec = st.session_state.chemical_reports[mat_id]
                st.success("Spectrometer Data Loaded Successfully!")
                st.dataframe(saved_spec["df"], width="stretch")
            
                numeric_comp = {
                    k.replace(" (%)", ""): v for k, v in saved_spec["comp"].items() 
                    if isinstance(v, (int, float)) and "Fe" not in k
                }
            
                if numeric_comp:
                    st.markdown("##### 📊 Alloy Elements Distribution (Excluding Base Iron)")   # [CLAUDE FIX UI7] prima "####": resta più piccolo della sezione che lo contiene
                    fig_chem, ax_chem = plt.subplots(figsize=(6, 3))
                    ax_chem.bar(list(numeric_comp.keys()), list(numeric_comp.values()), color="#28A745")
                    ax_chem.set_ylabel("Concentration [%]")
                    ax_chem.grid(axis="y", linestyle=":", alpha=0.7)
                    plt.xticks(rotation=45, ha="right")
                    fig_chem.tight_layout()
                    st.pyplot(fig_chem)
            else:
                st.info("No spectrometer report uploaded yet for this material.")

        with action_col:
            st.markdown("#### Dog Bone Tensile Test CSV Processing")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
            st.caption("Upload multiple CSV files corresponding to dog bone specimens for this material.")
            
            uploaded_dogbones = st.file_uploader(
                "Upload Dog Bone CSV Files", 
                type=["csv"], 
                accept_multiple_files=True,
                key=f"uploader_{mat_id}"
            )

            if st.button("Process & Save Dog Bone Data to Cloud", key=f"process_btn_{mat_id}"):
                if not uploaded_dogbones:
                    st.warning("Please upload at least one dog bone CSV file before processing.")
                else:
                    runs_data = []
                    os.makedirs("temp_uploads", exist_ok=True)
                    for uploaded_file in uploaded_dogbones:
                        temp_path = os.path.join("temp_uploads", uploaded_file.name)
                        with open(temp_path, "wb") as f:
                            f.write(uploaded_file.getbuffer())
                        runs_data.append(convert_curve(temp_path))
                    results_computed = average_curves(runs_data)
                    curve_payload_dict = {
                        "strain": results_computed["eng_strain_clean"].tolist() if hasattr(results_computed["eng_strain_clean"], "tolist") else list(results_computed["eng_strain_clean"]),
                        "stress_MPa": (results_computed["eng_stress_clean"] * 1000.0).tolist() if hasattr(results_computed["eng_stress_clean"], "tolist") else list(results_computed["eng_stress_clean"] * 1000.0),
                        "sigy_MPa": float(results_computed["sigy_GPa"] * 1000.0),
                        "uts_MPa": float(results_computed["uts_GPa"] * 1000.0),
                        "E_GPa": float(results_computed["E_GPa"]),
                        "elongation_pct": float(results_computed["elongation_pct"]),
                        "avg_strain": results_computed["avg_strain"].tolist() if hasattr(results_computed["avg_strain"], "tolist") else list(results_computed["avg_strain"]),
                        "avg_stress": results_computed["avg_stress"].tolist() if hasattr(results_computed["avg_stress"], "tolist") else list(results_computed["avg_stress"]),
                        "eng_strain_clean": results_computed["eng_strain_clean"].tolist() if hasattr(results_computed["eng_strain_clean"], "tolist") else list(results_computed["eng_strain_clean"]),
                        "eng_stress_clean": results_computed["eng_stress_clean"].tolist() if hasattr(results_computed["eng_stress_clean"], "tolist") else list(results_computed["eng_stress_clean"]),
                        "deck": results_computed["deck"]
                    }
                    st.session_state.experimental_curves[mat_id] = {
                        "strain": np.array(curve_payload_dict["strain"]),
                        "stress_MPa": np.array(curve_payload_dict["stress_MPa"]),
                        "sigy_MPa": curve_payload_dict["sigy_MPa"],
                        "uts_MPa": curve_payload_dict["uts_MPa"],
                        "E_GPa": curve_payload_dict["E_GPa"],
                        "elongation_pct": curve_payload_dict["elongation_pct"],
                        "avg_strain": np.array(curve_payload_dict["avg_strain"]),
                        "avg_stress": np.array(curve_payload_dict["avg_stress"]),
                        "eng_strain_clean": np.array(curve_payload_dict["eng_strain_clean"]),
                        "eng_stress_clean": np.array(curve_payload_dict["eng_stress_clean"]),
                        "deck": curve_payload_dict["deck"]
                    }
                    try:
                        mech_json_payload = json.dumps(curve_payload_dict)
                        with conn.session as s:
                            s.execute(
                                text("""
                                    UPDATE materials SET 
                                        experimental_curves_json = :mech_json,
                                        calculated_sigy_mpa = :sigy,
                                        calculated_uts_mpa = :uts,
                                        calculated_e_gpa = :egpa,
                                        calculated_elongation_pct = :elong
                                    WHERE id = :id
                                """),
                                params={
                                    "mech_json": mech_json_payload,
                                    "sigy": float(results_computed["sigy_GPa"] * 1000.0),
                                    "uts": float(results_computed["uts_GPa"] * 1000.0),
                                    "egpa": float(results_computed["E_GPa"]),
                                    "elong": float(results_computed["elongation_pct"]),
                                    "id": int(mat_id)
                                }
                            )
                            s.commit()
                            st.cache_data.clear() 
                            st.toast("Dog bone analysis saved to cloud via SQL!", icon="☁️")
                            st.success(f"Successfully processed and saved {len(runs_data)} specimen run(s)!")
                            st.rerun() 
                    except Exception as db_err:
                        st.warning(f"Cloud sync error for mechanical data: {db_err}")
            if mat_id not in st.session_state.experimental_curves:
                saved_json = mat_info.get("experimental_curves_json") if "experimental_curves_json" in mat_info else None
                if saved_json:
                    loaded_dict = json.loads(saved_json) if isinstance(saved_json, str) else saved_json
                    st.session_state.experimental_curves[mat_id] = {
                        "strain": np.array(loaded_dict["strain"]),
                        "stress_MPa": np.array(loaded_dict["stress_MPa"]),
                        "sigy_MPa": loaded_dict["sigy_MPa"],
                        "uts_MPa": loaded_dict["uts_MPa"],
                        "E_GPa": loaded_dict["E_GPa"],
                        "elongation_pct": loaded_dict["elongation_pct"],
                        "avg_strain": np.array(loaded_dict["avg_strain"]),
                        "avg_stress": np.array(loaded_dict["avg_stress"]),
                        "eng_strain_clean": np.array(loaded_dict["eng_strain_clean"]),
                        "eng_stress_clean": np.array(loaded_dict["eng_stress_clean"]),
                        "deck": loaded_dict["deck"]
                    }
            results = st.session_state.experimental_curves.get(mat_id, None)
            if results:
                st.metric(label="Calculated Young's Modulus (E)", value=f"{results['E_GPa']:.2f} GPa")
                st.metric(label="Calculated Lab Yield Avg (sigy)", value=f"{results['sigy_MPa']:.1f} MPa")
                st.metric(label="Calculated Lab Ultimate Stress (UTS)", value=f"{results['uts_MPa']:.1f} MPa")
                st.metric(label="Calculated Elongation (A%)", value=f"{results.get('elongation_pct', 0.0):.2f} %")
            else:
                st.info("Upload tensile test CSV logs above and click process to calculate true strain/stress properties.")

            if results:
                st.write("---")
                plot_col, deck_col = st.columns([1, 1])
                
                with plot_col:
                    st.markdown("#### 📈 Averaged Stress-Strain Trajectory")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
                    fig, ax = plt.subplots(figsize=(6, 4.5))
                    
                    ax.plot(results["avg_strain"], results["avg_stress"] * 1000.0, label="Raw Engineering Average", color="navy", linestyle="--")
                    ax.plot(results["eng_strain_clean"], results["eng_stress_clean"] * 1000.0, label="Monotonic Clean Filter", color="orange", lw=2)
                    
                    ax.set_xlabel("Strain [-]")
                    ax.set_ylabel("Stress [MPa]")
                    ax.grid(True, linestyle=":")
                    ax.legend()
                    st.pyplot(fig)

                with deck_col:
                    st.markdown("#### 💾 LS-DYNA Keyword Deck Export")   # [CLAUDE FIX UI7] prima st.subheader (sottotitolo più piccolo)
                    st.caption("MAT_024 card automatically generated from experimental curves.")
                    st.text_area("Keyword Output Preview", results["deck"], height=280)
                    
                    st.download_button(
                        label="📥 Download MAT_024 Keyword Deck (*.k)",
                        data=results["deck"],
                        file_name=f"MAT_024_{mat_info['grade']}_{int(mat_info['thickness']*100)}mm.k",
                        mime="text/plain"
                    )
#########################################################################################################################################################

#########################################################################################################################################################
##############################################  PRODUCTION HUB PAGE #####################################################################################
elif st.session_state.current_page == "PROD_HUB":
    if st.button("← Return to Central Portal"):
        st.session_state.current_page = "HOME"
        st.session_state.selected_material = None
        st.rerun()
        
    family_name = st.session_state.active_family.title()
    # [CLAUDE FIX UI4] titolo più piccolo (st.header) e linea subito sotto il titolo (prima st.title + st.write("---"));
    # il riepilogo dello split (B7) è ora sotto la linea, così titolo e linea restano vicini.
    st.header(f"{family_name} — Production Hub")
    st.markdown("<hr style='margin: 0 0 1rem 0;'>", unsafe_allow_html=True)
    # [CLAUDE FIX UI9] linee di separazione tra i riquadri del Production Hub (richiesta utente 14/12/2026): spazio
    # sopra la linea invariato (2rem), nessuno spazio sotto (prima st.write("---"): 2rem sopra e 2rem sotto, cioè
    # molto spazio tra la linea e il titolo successivo). Sotto resta solo lo spazio standard tra gli elementi.
    # [CLAUDE FIX UI9b] margine minimo sotto la linea (0.5rem = 8 px) per staccarla dal riquadro successivo
    # (richiesta utente 14/12/2026; con UI9 era 0 e la linea risultava quasi attaccata al riquadro).
    PROD_SECTION_HR = "<hr style='margin: 2rem 0 0.5rem 0;'>"
    # [CLAUDE FIX B7] riepilogo dell'ultimo split (con sfrido), mostrato una volta dopo il riavvio della pagina
    _split_msg = st.session_state.pop("split_last_msg", None)
    if _split_msg:
        st.success(_split_msg)
    
    prod_df = fetch_cloud_materials(family=st.session_state.active_family)
    
    if not prod_df.empty:
        prod_df['calc_weight_kg'] = prod_df['rd_remaining_weight_kg'].fillna(prod_df['coil_weight_kg'])
        prod_df['calc_length_mm'] = prod_df['rd_remaining_length_mm'].fillna(prod_df['coil_length_mm'])
        prod_df = prod_df[prod_df['calc_weight_kg'] > 0.001]
    if not prod_df.empty:
        temp_storage_df = prod_df.sort_values(by="id").reset_index(drop=True).copy()
        temp_storage_df['seq_id'] = temp_storage_df['id'].astype(int)   # [CLAUDE FIX B8] ID # = numero del coil nel database (colonna id): fisso, uguale in tutta l'app (prima: posizione nell'elenco, cambiava)
        
        # [CLAUDE FIX B4] -------------------------------------------------------------------------------------
        # Prima: venivano esclusi dal Warehouse TUTTI i coil il cui lotto_number coincideva con il lotto di un
        # qualsiasi coil con Component Code (figli compresi e coil diversi della stessa colata).
        # Ora le esclusioni sono esplicite e basate su id / posizione, non sul numero di lotto:
        #   1) padri realmente splittati -> riconosciuti tramite parent_id dei figli
        #      (hanno già peso residuo 0 e sono esclusi dal filtro peso: questo è un controllo di sicurezza)
        #   2) coil già passati in R&D (is_promoted = 1 oppure hub_section = 'RD') -> il Warehouse mostra
        #      solo i coil fisicamente in produzione, coerente con il filtro "Filter by Status" dell'R&D Deck.
        #      Restano comunque visibili nella tabella "Production Batch Queue" sottostante.
        split_parent_ids = set(
            pd.to_numeric(temp_storage_df['parent_id'], errors='coerce').dropna().astype(int).tolist()
        )
        is_split_parent = temp_storage_df['id'].astype(int).isin(split_parent_ids)

        # [CLAUDE FIX B9] stessa regola di tutta l'app (_is_in_rd: hub_section = 'RD')
        is_in_rd = temp_storage_df.apply(_is_in_rd, axis=1).astype(bool) if not temp_storage_df.empty \
            else pd.Series(False, index=temp_storage_df.index)

        temp_storage_df = temp_storage_df[~is_split_parent & ~is_in_rd]
        # [END CLAUDE FIX B4] ---------------------------------------------------------------------------------
        
        temp_storage_df['active_lot'] = temp_storage_df['lotto_number'].apply(
            lambda x: str(x).strip() if pd.notna(x) and str(x).strip() not in ['', 'None', 'nan'] else "Unknown Lot"
        )
        
        # [CLAUDE FIX B4] Costruzione con list comprehension invece di DataFrame.apply(axis=1):
        # con il nuovo filtro il Warehouse può restare vuoto (es. tutti i coil in R&D) e apply() su un
        # DataFrame vuoto restituisce un DataFrame, che non può essere assegnato a una colonna (errore).
        # [CLAUDE FIX UI11] peso dei coil con 2 decimali sia nel riepilogo della card ("Weight: … t", prima 3 decimali)
        # sia nel riquadro "LOTTO & ID DETAILS" (prima 1 decimale): stessi valori, come in tabella (UI10) e nel database (DB1).
        temp_storage_df['lot_detail'] = [
            f"<b>ID #{row['seq_id']}</b> : {row['active_lot']} <i>({row['calc_weight_kg']/1000.0:.2f} t, W {row.get('calc_length_mm', 0):.0f} mm)</i>"   # [CLAUDE FIX W1] W = larghezza; [CLAUDE FIX UI11] peso con 2 decimali (prima .1f)
            for _, row in temp_storage_df.iterrows()
        ]
        
        # [CLAUDE FIX W1] raggruppamento card: grade + spessore + LARGHEZZA (calc_length_mm = larghezza)
        grouped_storage = temp_storage_df.groupby(['grade', 'thickness', 'calc_length_mm']).agg(
            coil_count=('active_lot', 'count'),
            total_weight=('calc_weight_kg', 'sum'),
            lots=('lot_detail', lambda x: "<br/>".join(x.dropna().astype(str).tolist()))
        ).reset_index()
    else:
        grouped_storage = pd.DataFrame(columns=['grade', 'thickness', 'calc_length_mm', 'coil_count', 'total_weight', 'lots'])


    st.markdown(" Warehouse Coil Situation")
    st.caption("💡 *Click **'Manage Group'** on any card below to open the split and management window for its coils.*")
    if not grouped_storage.empty:
        cols_per_row = 4   # [CLAUDE FIX UI5] card del Warehouse per riga: 4 (prima 3), richiesta utente 02/12/2026
        card_rows = [grouped_storage.iloc[i:i+cols_per_row] for i in range(0, len(grouped_storage), cols_per_row)]
        
        coil_svg = """<svg width="75" height="62" viewBox="0 0 120 100" style="margin: 0 4px 4px 0; filter: drop-shadow(1px 2px 2px rgba(0,0,0,0.15));">
    <ellipse cx="40" cy="50" rx="30" ry="42" fill="#d0d0d0" stroke="#444" stroke-width="4"/>
    <path d="M 40 8 L 85 8 C 98 8, 98 92, 85 92 L 40 92" fill="#e8e8e8" stroke="#444" stroke-width="4"/>
    <path d="M 25 22 L 70 22" stroke="#222" stroke-width="5" stroke-linecap="round"/>
    <path d="M 25 78 L 70 78" stroke="#222" stroke-width="5" stroke-linecap="round"/>
    <ellipse cx="85" cy="50" rx="14" ry="42" fill="#fcfcfc" stroke="#444" stroke-width="4"/>
    <ellipse cx="85" cy="50" rx="10" ry="30" fill="#e0e0e0" stroke="#666" stroke-width="2"/>
    <ellipse cx="85" cy="50" rx="5" ry="15" fill="#333"/>
</svg>"""

        for row_idx, row_df in enumerate(card_rows):
            grid_cols = st.columns(cols_per_row)
            for col_idx, (_, row) in enumerate(row_df.iterrows()):
                with grid_cols[col_idx]:
                    grade = row['grade']
                    thick = row['thickness']
                    length = row['calc_length_mm']
                    count = row['coil_count']
                    tot_w_kg = row['total_weight']
                    tot_w_tons = tot_w_kg / 1000.0
                    lots_list = row['lots']
                    
                    is_low = (tot_w_tons <= 20.0) or (count < 2)
                    border_color = "#ff4b4b" if is_low else "#2e7d32"
                    bg_color = "#fff5f5" if is_low else "#f1f8e9"  
                    # [CLAUDE FIX UI6] card tutte della stessa altezza, così i pulsanti "Manage / Split Group" sono allineati:
                    #   - riga delle icone ad altezza fissa con al massimo WH_MAX_ICONS icone; se i coil sono di più
                    #     compare "+N" (prima una icona per coil: con molti coil le icone andavano a capo e la card cresceva);
                    #   - riquadro "LOTTO & ID DETAILS" ad altezza fissa (barra di scorrimento se i coil sono tanti).
                    WH_MAX_ICONS = 3
                    shown_icons = min(int(count), WH_MAX_ICONS)
                    extra_icons = int(count) - shown_icons
                    coil_icons_html = "".join([coil_svg for _ in range(shown_icons)]) + (
                        f'<span style="font-size: 15px; font-weight: bold; color: #555; margin-left: 4px;">+{extra_icons}</span>'
                        if extra_icons > 0 else "")
                    
                    card_html = f"""<div style="border: 2px solid {border_color}; background-color: {bg_color}; padding: 14px; border-radius: 8px; text-align: left; box-shadow: 0 2px 4px rgba(0,0,0,0.06); width: 100%; box-sizing: border-box; margin-bottom: 6px;">
<div style="font-weight: bold; color: #111; font-size: 16px; margin-bottom: 8px;">
{grade} | {thick} mm | W {length:.0f} mm
</div>
<div style="margin-bottom: 8px; display: flex; justify-content: flex-start; align-items: center; flex-wrap: nowrap; height: 66px; overflow: hidden;">
{coil_icons_html}
</div>
<div style="font-size: 13px; color: #333; margin-bottom: 8px;">
<b>Coils:</b> <span style="color: {'#ff4b4b' if count < 2 else '#1f77b4'}; font-weight: bold;">{count}</span> | <b>Weight:</b> <span style="color: {border_color}; font-weight: bold;">{tot_w_tons:.2f} t</span>
</div>
<div style="font-size: 12px; color: #111; line-height: 1.6; height: 90px; box-sizing: border-box; overflow-y: auto; background: rgba(255,255,255,0.85); padding: 8px; border-radius: 6px; border: 1px solid #ddd;">
<b style="color: #000; font-size: 12px;">LOTTO & ID DETAILS:</b><br/>{lots_list}
</div>
</div>"""      
                    with st.container():
                        st.markdown(card_html, unsafe_allow_html=True)
                        
                        # [CLAUDE FIX B5] Il gruppo della card è grade + spessore + LARGHEZZA (vedi groupby sopra).
                        # Prima il filtro usava solo grade + spessore: "Manage / Split Group" mostrava anche i coil di
                        # altre card con larghezza diversa. Ora la finestra elenca solo i coil della card cliccata.
                        group_rows = temp_storage_df[
                            (temp_storage_df['grade'] == grade) & 
                            (temp_storage_df['thickness'] == thick) &
                            (temp_storage_df['calc_length_mm'] == length)
                        ]
                        
                        btn_key = f"manage_group_btn_{row_idx}_{col_idx}"
                        if st.button(f"⚙️ Manage / Split Group", key=btn_key, width="stretch"):
                            open_coil_management_dialog(grade, thick, length, group_rows)
    else:
        st.info("No active coils currently in storage.")
    
    st.markdown(PROD_SECTION_HR, unsafe_allow_html=True)   # [CLAUDE FIX UI9] prima st.write("---")
    # [CLAUDE FIX UI8] nuovo ordine dei riquadri del Production Hub (richiesta utente 14/12/2026):
    # Warehouse Coil Situation -> Manual Form Entry & File Upload -> Production Batch Queue (con Actions & Edits)
    # -> Quality Verification Hub (ora espandibile). Prima: Warehouse -> Quality Verification -> Production Batch
    # Queue -> Actions & Edits -> Manual Form Entry. Blocchi spostati senza modifiche al loro contenuto (i tre blocchi
    # sono indipendenti: usano solo prod_df, caricato sopra).
    with st.expander(" Manual Form Entry & File Upload (New Batch)", expanded=False):
        entry_tab1, entry_tab2 = st.tabs(["Manual Form Entry", "📁 File Upload (.txt / .csv / .xlsx)"])
        
        with entry_tab1:
            # [CLAUDE FIX B17] clear_on_submit disattivato: se i dati sono incompleti i valori inseriti restano nel form.
            # Dopo un salvataggio riuscito il form viene svuotato cambiando la sua chiave (contatore "manual_form_ver").
            if "manual_form_ver" not in st.session_state:
                st.session_state.manual_form_ver = 0
            with st.form(f"prod_form_manual_{st.session_state.manual_form_ver}", clear_on_submit=False):
                ca, cb = st.columns(2)
                with ca:
                    grade = _grade_select("1. Material Grade / Name")   # [CLAUDE FIX GR1] elenco a discesa (prima testo libero)
                    thickness = st.number_input("2. Thickness [mm]", value=None, step=0.1)
                    sig_yield = st.number_input("3. Yield Stress σ_yield [MPa]", value=None, step=5.0)
                    sig_fail = st.number_input("4. Ultimate Stress σ_uts [MPa]", value=None, step=5.0)
                    elongation = st.number_input("5. Elongation [%]", value=None, step=0.5)
                with cb:
                    lotto_padre = st.text_input("6. Lotto Father", value="")
                    lotto_figlio = st.text_input("7. Component Code", value="")
                    provider = st.text_input("8. Material Supplier", value="")
                    coil_weight_tons = st.number_input("9. Coil Weight [TON]", value=None, step=10.0, format="%.2f")   # [CLAUDE FIX UI12] peso con 2 decimali (prima %.3f)
                    # [CLAUDE FIX W1] coil_length_mm = LARGHEZZA coil: prima "10. Coil Length [mm]"
                    coil_length = st.number_input("10. Coil Width [mm]", value=None, step=10.0)
                
                uploaded_cert = st.file_uploader("Upload Test Certificate (.pdf, .png, .jpg)", type=["pdf", "png", "jpg", "jpeg"])
                
                if st.form_submit_button("💾 Save Batch", width="stretch"):
                    # [CLAUDE FIX B17] controllo campi obbligatori prima di salvare
                    new_coil_errors = _validate_new_coil(grade, thickness, sig_yield, sig_fail, elongation,
                                                         lotto_padre, lotto_figlio, coil_weight_tons, coil_length)
                    if new_coil_errors:
                        st.error("❌ Coil NON salvato. Correggi i dati:\n\n- " + "\n- ".join(new_coil_errors))
                    else:   # [CLAUDE FIX B17] salvataggio solo se i dati sono completi
                        cert_url = None
                        active_lotto_label = lotto_padre if lotto_padre else (lotto_figlio if lotto_figlio else "batch")
                        if uploaded_cert is not None:
                            cert_url = upload_certificate_to_cloud(uploaded_cert, active_lotto_label)

                        coil_weight_kg_val = (coil_weight_tons * 1000.0) if coil_weight_tons else 0.0

                        insert_cloud_material(
                            grade, thickness, sig_yield, sig_fail, elongation, 
                            lotto_padre=lotto_padre, lotto_figlio=lotto_figlio, provider=provider, 
                            family=st.session_state.active_family,
                            cert_path=cert_url,
                            coil_weight=coil_weight_kg_val,
                            coil_length_mm=coil_length
                        )
                        st.cache_data.clear()
                        # [CLAUDE FIX C1] se il certificato era stato allegato ma l'upload è fallito, il coil è comunque
                        # registrato: si mostra un avviso e NON si fa rerun (altrimenti l'errore sparirebbe subito).
                        st.session_state.manual_form_ver += 1   # [CLAUDE FIX B17] svuota il form al prossimo caricamento
                        if uploaded_cert is not None and not cert_url:
                            st.warning(f"⚠️ Coil registrato con stato '{QS_LABELS[QS_PENDING]}', ma il certificato NON è stato caricato (vedi errore sopra). "
                                       "Puoi caricarlo dopo da 'Edit Selected Batch Values'.")
                        else:
                            st.toast(f"✅ Batch registered into Production database with '{QS_LABELS[QS_PENDING]}' status!")   # [CLAUDE FIX B9]
                            st.rerun()

        with entry_tab2:
            if "file_uploader_key" not in st.session_state:
                st.session_state.file_uploader_key = 0

            uploaded_file = st.file_uploader("Upload Batch Import File", type=["txt", "csv", "xlsx"], key=f"uploader_{st.session_state.file_uploader_key}")  
            if uploaded_file is not None:
                try:
                    filename = uploaded_file.name.lower()
                    if filename.endswith(".txt") or filename.endswith(".csv"):
                        df_upload = pd.read_csv(
                            uploaded_file, 
                            header=None,
                            names=["grade", "thickness", "yield_ns", "uts_ns", "elong_ns", "lotto_number", "lotto_figlio", "provider", "coil_weight_TON", "coil_length_mm"]
                        )
                    elif filename.endswith(".xlsx"):
                        df_upload = pd.read_excel(uploaded_file)
                        if "lotto_figlio" not in df_upload.columns:
                            df_upload["lotto_figlio"] = None
                        if "coil_weight_kg" in df_upload.columns and "coil_weight_TON" not in df_upload.columns:
                            df_upload = df_upload.rename(columns={"coil_weight_kg": "coil_weight_TON"})
                        # [CLAUDE FIX W1] il file Excel può usare la colonna "coil_width_mm" (nuova) o "coil_length_mm" (vecchia)
                        if "coil_width_mm" in df_upload.columns and "coil_length_mm" not in df_upload.columns:
                            df_upload = df_upload.rename(columns={"coil_width_mm": "coil_length_mm"})

                    for col in ["grade", "lotto_number", "lotto_figlio", "provider"]:
                        if col in df_upload.columns:
                            df_upload[col] = df_upload[col].astype(str).str.strip()
                            df_upload[col] = df_upload[col].apply(lambda x: None if x in ["nan", "None", ""] else x)

                    # [CLAUDE FIX W1] in anteprima la colonna larghezza è mostrata come "coil_width_mm"
                    st.dataframe(df_upload.rename(columns={"coil_length_mm": "coil_width_mm"}), width="stretch", hide_index=True)

                    if st.button("Import Batches to Database", width="stretch"):
                        success_count = 0
                        skipped_rows = []   # [CLAUDE FIX B17] righe scartate per dati mancanti
                        for _, r in df_upload.iterrows():
                            try:
                                def safe_float(val):
                                    if pd.isna(val) or str(val).strip().lower() in ["nan", "none", ""]:
                                        return 0.0
                                    cleaned = ''.join(c for c in str(val) if c.isdigit() or c in '.-')
                                    return float(cleaned) if cleaned else 0.0

                                grade = str(r.get("grade", "Unknown"))
                                thickness = safe_float(r.get("thickness", 0.0))
                                yield_val = safe_float(r.get("yield_mpa") if "yield_mpa" in r else r.get("yield_ns", 0.0))
                                uts_val = safe_float(r.get("uts_mpa") if "uts_mpa" in r else r.get("uts_ns", 0.0))
                                elong_val = safe_float(r.get("elongation_pct") if "elongation_pct" in r else r.get("elong_ns", 0.0))
                                
                                lotto_num = r.get("lotto_number")
                                lotto_son = r.get("lotto_figlio")
                                provider = str(r.get("provider", ""))
                                w_tons = safe_float(r.get("coil_weight_TON", 0.0))
                                l_mm = safe_float(r.get("coil_length_mm", 0.0))   # [CLAUDE FIX W1] = larghezza coil [mm]

                                # [CLAUDE FIX B17] stesse regole del Manual Form: le righe incomplete vengono saltate
                                row_errors = _validate_new_coil(r.get("grade"), thickness, yield_val, uts_val, elong_val,
                                                                lotto_num, lotto_son, w_tons, l_mm)
                                if row_errors:
                                    skipped_rows.append(f"Riga {int(_) + 1} (lotto {lotto_num or lotto_son or '-'}): " + "; ".join(row_errors))
                                    continue
                                
                                insert_cloud_material(
                                    grade=grade, thickness=thickness, yield_mpa=yield_val, uts_mpa=uts_val, elongation=elong_val,
                                    lotto_padre=lotto_num, lotto_figlio=lotto_son, provider=provider,
                                    family=st.session_state.active_family, cert_path=None,
                                    coil_weight=w_tons * 1000.0, coil_length_mm=l_mm
                                )
                                success_count += 1
                            except Exception as ex:
                                st.error(f"Error importing row: {ex}")
                        
                        # [CLAUDE FIX B17] se ci sono righe scartate non si fa rerun, così l'elenco resta visibile
                        if skipped_rows:
                            st.warning(f"⚠️ {len(skipped_rows)} righe NON importate per dati mancanti o non validi:\n\n- " + "\n- ".join(skipped_rows))
                        if success_count > 0:
                            st.success(f"Successfully imported {success_count} batches!")
                            st.cache_data.clear()
                            if not skipped_rows:
                                st.rerun()
                except Exception as e:
                    st.error(f"Error reading upload file: {e}")

    st.markdown(PROD_SECTION_HR, unsafe_allow_html=True)   # [CLAUDE FIX UI9] prima st.write("---")

    st.markdown(f"###  Production Batch Queue ({family_name})")
    st.caption("💡 *Rows highlighted in light red indicate any Lotto at or below the 20 Ton low-stock threshold.*")
    search_query = st.text_input("🔍 Search by ID, Lotto Number, or Component Code", value="")
    
    dropdown_options_df = pd.DataFrame()
    if not prod_df.empty:
        prod_df['current_weight_kg'] = prod_df['rd_remaining_weight_kg'].fillna(prod_df['coil_weight_kg'])
        prod_df['current_length_mm'] = prod_df['rd_remaining_length_mm'].fillna(prod_df['coil_length_mm'])
        prod_df['current_weight_kg'] = prod_df['current_weight_kg'].apply(lambda x: 0.0 if x <= 0.001 else x)
        prod_df['current_length_mm'] = prod_df['current_length_mm'].apply(lambda x: 0.0 if x <= 0.01 else x)

        prod_df['current_weight_tons'] = prod_df['current_weight_kg'] / 1000.0

        display_df = prod_df[[
            "id", "grade", "thickness", "yield_mpa", "uts_mpa", "elongation_pct", 
            "current_weight_tons", "current_length_mm", "lotto_number", "lotto_figlio", "provider", 
            "rd_remaining_weight_kg", "is_promoted", "quality_status", "hub_section"   # [CLAUDE FIX A2b] + hub_section
        ]].copy()
        
        display_df = display_df.sort_values(by="id").reset_index(drop=True)
        
        display_df["ID"] = display_df["id"].astype(int)   # [CLAUDE FIX B8] ID # = numero del coil nel database (colonna id): fisso, uguale in tutta l'app (prima: posizione nell'elenco, cambiava)
        display_df["real_db_id"] = display_df["id"]


        # [CLAUDE FIX C] usa la funzione determine_status unica (definita prima di "upload chemical composition")
        display_df["Status"] = display_df.apply(determine_status, axis=1)
        display_df = display_df.drop(columns=["id", "rd_remaining_weight_kg", "is_promoted", "quality_status", "hub_section"])   # [CLAUDE FIX A2b]
        
        display_df = display_df.rename(columns={
            "current_weight_tons": "Remaining Weight [TON]",
            "current_length_mm": "Width [mm]",          # [CLAUDE FIX W1] prima "Remaining Length [mm]"
            "lotto_number": "Lotto Father",
            "lotto_figlio": "Component Code"
        })
        if search_query.strip():
            q = search_query.strip().lower()
            mask = (
                display_df["ID"].astype(str).str.lower().str.contains(q) |
                display_df["Lotto Father"].astype(str).str.lower().str.contains(q) | 
                display_df["Component Code"].astype(str).str.lower().str.contains(q)
            )
            display_df = display_df[mask]
        dropdown_options_df = display_df.copy()
        cols_order = [
            "ID", "grade", "thickness", "yield_mpa", "uts_mpa", "elongation_pct", 
            "Remaining Weight [TON]", "Width [mm]", "Lotto Father", "Component Code", "provider", "Status", "real_db_id"
        ]
        table_display_view = display_df[[c for c in cols_order if c in display_df.columns and c != "real_db_id"]]
        #EZIO LOW STOCK 
        def highlight_low_stock(row):
            w_tons = row.get('Remaining Weight [TON]', 0)
            if 0.0001 < w_tons <= 20.0:
                return ['background-color: #ffebee'] * len(row)
            return [''] * len(row)
        styled_df = table_display_view.style.apply(highlight_low_stock, axis=1)
        # [CLAUDE FIX UI10] numeri della tabella con 2 decimali (richiesta utente 15/12/2026): prima comparivano con 6
        # decimali (es. 3.000000). Solo formato a video: i valori nel database e quelli usati da Actions & Edits
        # (dropdown_options_df) restano completi. Celle vuote -> "-".
        def _fmt_2dec(v):
            try:
                return "-" if v is None or pd.isna(v) else f"{float(v):.2f}"
            except (TypeError, ValueError):
                return str(v)
        _two_dec_cols = ["thickness", "yield_mpa", "uts_mpa", "elongation_pct", "Remaining Weight [TON]", "Width [mm]"]
        styled_df = styled_df.format({c: _fmt_2dec for c in _two_dec_cols if c in table_display_view.columns})
        # [END CLAUDE FIX UI10] ------------------------------------------------------------------------------------
        st.dataframe(styled_df, width="stretch", hide_index=True)
    else:
        st.info("No production batches in database queue.")
    st.markdown(PROD_SECTION_HR, unsafe_allow_html=True)   # [CLAUDE FIX UI9] prima st.write("---")
    st.markdown(" Actions & Edits")
    
    with st.container(border=True):
        table_df = dropdown_options_df if not dropdown_options_df.empty else pd.DataFrame()
        if not table_df.empty:
            batch_options = {}
            default_index = 0
            preset_id = st.session_state.get("preset_selected_id", None)
            for seq_idx, (_, row) in enumerate(table_df.iterrows(), 1):
                db_id = int(row["real_db_id"])
                grade = str(row.get("grade", ""))
                father = str(row.get("Lotto Father", ""))
                son = str(row.get("Component Code", ""))
                father_str = father if father != "None" and father != "" else ""
                son_str = son if son != "None" and son != "" else "" 
                if father_str and son_str:
                    lotto_str = f"{father_str} → {son_str}"
                elif son_str:
                    lotto_str = son_str
                else:
                    lotto_str = father_str if father_str else "No Lotto"     
                # [CLAUDE FIX B8] prima "ID #{seq_idx}": numerazione ripartiva da 1 sui risultati della ricerca
                label = f"ID #{int(row['ID'])} | {grade} | Lotto: {lotto_str}"
                batch_options[label] = db_id
                if preset_id is not None and db_id == int(preset_id):
                    default_index = seq_idx - 1
            selected_label = st.selectbox(
                "Select Production Batch", 
                options=list(batch_options.keys()), 
                index=default_index,
                key="actions_batch_select_box"
            )
            selected_prod_id = batch_options[selected_label]
            if preset_id is not None:
                st.session_state.preset_selected_id = None
            matching_rows = prod_df[prod_df['id'] == selected_prod_id]
            if not matching_rows.empty:
                selected_row = matching_rows.iloc[0]
                is_already_promoted = _is_in_rd(selected_row)   # [CLAUDE FIX B9] posizione da hub_section
                act_col1, act_col2 = st.columns(2)
                with act_col1:
                    if is_already_promoted:
                        st.info("Already in R&D")
                    else:
                        _render_move_to_rd_button(selected_row, selected_prod_id)   # [CLAUDE FIX C2] codice comune
                with act_col2:
                    if "confirm_delete_id" not in st.session_state:
                        st.session_state.confirm_delete_id = None

                    if st.session_state.confirm_delete_id == selected_prod_id:
                        st.warning("Are you sure?")
                        col_yes, col_no = st.columns(2)
                        with col_yes:
                            if st.button("Yes, Delete", key=f"yes_del_{selected_prod_id}", width="stretch"):
                                delete_cloud_material(selected_prod_id)
                                st.session_state.confirm_delete_id = None
                                st.success("Batch deleted!")
                                st.cache_data.clear()
                                st.rerun()
                        with col_no:
                            if st.button("Cancel", key=f"no_del_{selected_prod_id}", width="stretch"):
                                st.session_state.confirm_delete_id = None
                                st.rerun()
                    else:
                        if st.button("🗑 Delete Batch", width="stretch"):
                            st.session_state.confirm_delete_id = selected_prod_id
                            st.rerun()

                with st.expander("✏️ Edit Selected Batch Values"):
                    _render_edit_form(selected_row, selected_prod_id)   # [CLAUDE FIX C2] codice comune

                with st.expander(" Split Coil (Father -> Sons)", expanded=False):
                    _render_split_form(selected_row, selected_prod_id)   # [CLAUDE FIX C2] codice comune
            else:
                st.warning("Selected batch details not found in production data.")
        else:
            st.info("No production batches found in the current view.")

    st.markdown(PROD_SECTION_HR, unsafe_allow_html=True)   # [CLAUDE FIX UI9] prima st.write("---")

    # [CLAUDE FIX UI8] riquadro espandibile come "Manual Form Entry" (richiesta utente 14/12/2026); prima
    # st.container(border=True) sempre aperto con il titolo st.markdown(" Quality Verification Hub (Tensile Testing)").
    with st.expander(" Quality Verification Hub (Tensile Testing)", expanded=False):
        # [CLAUDE FIX B1] testo generato dalle costanti di tolleranza (non più scritto a mano)
        # [CLAUDE FIX B1b] la percentuale dell'allungamento (QV_ELONG_ALLOWANCE_PCT, 10 % da QV3) è relativa al valore di certificato
        st.caption(f" *Input 3 tensile test measurements. Fields start blank. Includes a professional {QV_STRESS_ALLOWANCE_MPA:.0f} MPa (yield / UTS) / {QV_ELONG_ALLOWANCE_PCT:.0f}% of the certificate elongation industrial engineering allowance buffer.*")

        if not prod_df.empty:
            qv_col1, qv_col2 = st.columns([1, 1.5], gap="large")
            
            with qv_col1:
                st.markdown(" Select Batch")
                temp_qv_df = prod_df.sort_values(by="id").reset_index(drop=True)
                temp_qv_df['seq_id'] = temp_qv_df['id'].astype(int)   # [CLAUDE FIX B8] ID # = numero del coil nel database (colonna id): fisso, uguale in tutta l'app (prima: posizione nell'elenco, cambiava)
                qv_options = {}
                for _, r in temp_qv_df.iterrows():
                    seq_id = int(r["seq_id"])
                    real_db_id = int(r["id"])
                    g_name = str(r.get("grade", ""))
                    l_num = str(r.get("lotto_number", ""))
                    l_label = l_num if l_num != "None" and l_num != "" else f"DB-{real_db_id}"
                    # [CLAUDE FIX B8] anche il Component Code (come nel menu Actions): prima i figli dello split
                    # comparivano tutti come "Lotto: <padre>" e non si distinguevano
                    l_son = str(r.get("lotto_figlio") or "").strip()
                    if l_son and l_son != "None":
                        l_label = f"{l_label} → {l_son}" if l_num not in ("", "None") else l_son
                    qv_options[f"ID #{seq_id} | {g_name} | Lotto: {l_label}"] = real_db_id
                selected_qv_label = st.selectbox("Choose Coil for Lab Verification", options=list(qv_options.keys()), key="qv_batch_select")
                selected_qv_id = qv_options[selected_qv_label]
                
                qv_row = prod_df[prod_df['id'] == selected_qv_id].iloc[0]
                # [CLAUDE FIX B2] -------------------------------------------------------------------------------------
                # Decisione utente: la verifica confronta le prove SOLO con i valori del CERTIFICATO del fornitore.
                # Prima il riquadro diceva "Certificate & EN10025 Reference Targets" e "Min ...", ma il calcolo usava
                # già i valori del certificato (get_en10025_limits non è mai stata usata nella verifica).
                # Ora il riquadro mostra i valori del certificato e le soglie minime effettive (con tolleranza B1).
                _cy = _safe_num(qv_row.get('yield_mpa'))
                _cu = _safe_num(qv_row.get('uts_mpa'))
                _ce = _safe_num(qv_row.get('elongation_pct'))
                st.info(f"""
                **📋 Supplier Certificate Reference Values (verification basis):**
                - **Yield ($\\sigma_{{yield}}$):** **{_cy:.1f} MPa** → min. accepted with tolerance: {f'{_cy - QV_STRESS_ALLOWANCE_MPA:.1f} MPa' if _cy > 0 else 'n/d'}
                - **UTS ($\\sigma_{{uts}}$):** **{_cu:.1f} MPa** → min. accepted with tolerance: {f'{_cu - QV_STRESS_ALLOWANCE_MPA:.1f} MPa' if _cu > 0 else 'n/d'}
                - **Elongation:** **{_ce:.1f} %** → min. accepted with tolerance: {f'{_ce * (1.0 - QV_ELONG_ALLOWANCE_PCT / 100.0):.2f} %' if _ce > 0 else 'n/d'}
                """)
                cert_values_ok = (_cy > 0 and _cu > 0 and _ce > 0)   # [CLAUDE FIX B2] senza certificato niente verifica
                if not cert_values_ok:
                    st.warning("⚠️ Valori del certificato mancanti o pari a 0: inseriscili con 'Edit Selected Batch Values'. "
                               "Senza i valori del certificato la verifica non può essere eseguita.")
                # [END CLAUDE FIX B2] ---------------------------------------------------------------------------------
            with qv_col2:
                st.markdown("#### 📊 Enter 3 Tensile Test Samples")
                # [CLAUDE FIX A5] esito dell'ultima valutazione (mostrato una sola volta dopo il salvataggio)
                _qv_last = st.session_state.pop("qv_last_result", None)
                if _qv_last and _qv_last[0] == int(selected_qv_id):
                    {"success": st.success, "info": st.info, "error": st.error}[_qv_last[1]](_qv_last[2])
                # [CLAUDE FIX A6] prove di trazione già salvate per il coil selezionato
                _saved_lab = _lab_tests_from_json(qv_row.get("lab_tensile_json"))
                if _saved_lab.get("tests"):
                    # [CLAUDE FIX UI8] st.popover invece di st.expander: ora la Quality Verification è dentro un riquadro
                    # espandibile e Streamlit non ammette un expander dentro un altro (errore). Il pulsante apre un pannello.
                    with st.popover(f"🧪 Ultima verifica salvata ({_saved_lab.get('date', '-')}) — {_qs_label(_saved_lab.get('result'))}"):   # [CLAUDE FIX B9]
                        _rows = [{"Prova": f"Test {i+1}", "Yield [MPa]": t.get("yield_mpa"), "UTS [MPa]": t.get("uts_mpa"), "A [%]": t.get("elong_pct")}
                                 for i, t in enumerate(_saved_lab["tests"])]
                        _avg = _saved_lab.get("avg", {})
                        _rows.append({"Prova": "Media", "Yield [MPa]": _avg.get("yield_mpa"), "UTS [MPa]": _avg.get("uts_mpa"), "A [%]": _avg.get("elong_pct")})
                        st.dataframe(pd.DataFrame(_rows), width="stretch", hide_index=True)
                        # [CLAUDE FIX QV2] stato scelto a mano e motivazione (verifiche salvate dopo QV2)
                        if _saved_lab.get("manual_override"):
                            st.caption(f"✋ Stato scelto manualmente (proposta del calcolo: {_qs_label(_saved_lab.get('proposed_result'))}). "
                                       f"Motivazione: {_saved_lab.get('reason') or '-'}")
                        elif _saved_lab.get("reason"):
                            st.caption(f"Stato come proposto dal calcolo. Motivazione: {_saved_lab.get('reason')}")
                        st.caption("Compilando di nuovo il form, questa verifica viene sostituita.")
                with st.form(key=f"quality_verification_form_{selected_qv_id}"):
                    # [CLAUDE FIX C] "\\sigma" (prima "\sigma": avviso Python "invalid escape sequence")
                    st.markdown("**1. Yield Stress ($\\sigma_{yield}$ - MPa)**")
                    y1, y2, y3 = st.columns(3)
                    with y1: t1_y = st.number_input("Test 1", value=None, step=1.0, format="%.1f", placeholder="e.g. 525.0", key=f"t1_y_{selected_qv_id}")
                    with y2: t2_y = st.number_input("Test 2", value=None, step=1.0, format="%.1f", placeholder="e.g. 525.0", key=f"t2_y_{selected_qv_id}")
                    with y3: t3_y = st.number_input("Test 3", value=None, step=1.0, format="%.1f", placeholder="e.g. 525.0", key=f"t3_y_{selected_qv_id}")
                    
                    st.markdown("**2. Ultimate Tensile Strength ($\\sigma_{uts}$ - MPa)**")
                    u1, u2, u3 = st.columns(3)
                    with u1: t1_u = st.number_input("Test 1", value=None, step=1.0, format="%.1f", placeholder="e.g. 580.0", key=f"t1_u_{selected_qv_id}")
                    with u2: t2_u = st.number_input("Test 2", value=None, step=1.0, format="%.1f", placeholder="e.g. 580.0", key=f"t2_u_{selected_qv_id}")
                    with u3: t3_u = st.number_input("Test 3", value=None, step=1.0, format="%.1f", placeholder="e.g. 580.0", key=f"t3_u_{selected_qv_id}")
                    
                    st.markdown("**3. Elongation Percentage (%)**")
                    e1, e2, e3 = st.columns(3)
                    with e1: t1_e = st.number_input("Test 1", value=None, step=0.1, format="%.1f", placeholder="e.g. 24.0", key=f"t1_e_{selected_qv_id}")
                    with e2: t2_e = st.number_input("Test 2", value=None, step=0.1, format="%.1f", placeholder="e.g. 24.0", key=f"t2_e_{selected_qv_id}")
                    with e3: t3_e = st.number_input("Test 3", value=None, step=0.1, format="%.1f", placeholder="e.g. 24.0", key=f"t3_e_{selected_qv_id}")
                    
                    submit_verification = st.form_submit_button(" Calculate Averages & Evaluate Status", width="stretch")
                    if submit_verification:
                        inputs_list = [t1_y, t2_y, t3_y, t1_u, t2_u, t3_u, t1_e, t2_e, t3_e]
                        if any(val is None for val in inputs_list):
                            st.warning(" Please fill in all 9 tensile test input fields before evaluating.")
                        elif not cert_values_ok:   # [CLAUDE FIX B2] confronto impossibile senza valori di certificato
                            st.error("❌ Verifica non eseguita: mancano i valori del certificato (Yield / UTS / Elongation) per questo coil.")
                        else:
                            # [CLAUDE FIX A5] -------------------------------------------------------------------------
                            # PROBLEMA: il calcolo delle tolleranze, la valutazione e il salvataggio erano FUORI da
                            # questo "else" (errore di indentazione). Premendo il pulsante con campi vuoti compariva
                            # l'avviso ma il codice proseguiva e l'app andava in errore (NameError: ref_y / avg_y).
                            # SOLUZIONE: tutto il blocco di valutazione e salvataggio è stato spostato dentro l'"else":
                            # viene eseguito solo quando tutti i 9 campi sono compilati.
                            # Inoltre i valori di riferimento del certificato sono letti con _safe_num() (vuoto -> 0,
                            # invece di NaN che faceva risultare sempre "Rejected").
                            avg_y = (t1_y + t2_y + t3_y) / 3.0
                            avg_u = (t1_u + t2_u + t3_u) / 3.0
                            avg_e = (t1_e + t2_e + t3_e) / 3.0
                            
                            ref_y = _safe_num(qv_row.get('yield_mpa'))
                            ref_u = _safe_num(qv_row.get('uts_mpa'))
                            ref_e = _safe_num(qv_row.get('elongation_pct'))
                        
                            #EZIO  tensile testing values 
                            # [CLAUDE FIX B1] prima 30.0 MPa / 7.0 % -> ora costanti QV_* (10 MPa / 5 %)
                            stress_allowance_mpa = QV_STRESS_ALLOWANCE_MPA
                            elong_allowance_pct = QV_ELONG_ALLOWANCE_PCT

                            effective_ref_y = ref_y - stress_allowance_mpa
                            effective_ref_u = ref_u - stress_allowance_mpa
                            effective_ref_e = ref_e * (1.0 - elong_allowance_pct / 100.0)   # [CLAUDE FIX B1b] 5 % del valore (prima: ref_e - 5 punti)
                            # [CLAUDE FIX QV3] medie e soglie arrotondate a 4 decimali prima del confronto: senza
                            # arrotondamento un valore UGUALE al minimo poteva risultare inferiore per l'aritmetica del
                            # computer (es. 31 x 0,9 = 27,900000000000002 > media 27,9 -> "Non conforme" invece che "con riserva").
                            # Anche i valori del certificato: le colonne REAL del database li restituiscono con errori
                            # di rappresentazione (es. 31,2 -> 31,200000762...), e una media di 31,2 risultava "sotto".
                            ref_y, ref_u, ref_e = round(ref_y, 4), round(ref_u, 4), round(ref_e, 4)
                            avg_y, avg_u, avg_e = round(avg_y, 4), round(avg_u, 4), round(avg_e, 4)
                            effective_ref_y = round(effective_ref_y, 4)
                            effective_ref_u = round(effective_ref_u, 4)
                            effective_ref_e = round(effective_ref_e, 4)

                            averages_txt = f"Medie: σ_yield {avg_y:.1f} MPa | σ_uts {avg_u:.1f} MPa | A {avg_e:.1f} %"
                            # [CLAUDE FIX QV1] -----------------------------------------------------------------------
                            # Esito con il dettaglio di OGNI valore (segnalazione utente 09/12/2026): prima il messaggio
                            # diceva "Averages are (slightly) below the supplier certificate values" anche quando solo
                            # uno dei tre valori era basso (es. allungamento), facendo sembrare bassi anche snervamento
                            # e rottura. La regola dell'esito NON cambia (B1/B2): verificato se tutti >= certificato,
                            # con riserva se tutti >= minimo con tolleranza, altrimenti non conforme.
                            #   ✅ >= certificato   ⚠️ sotto il certificato ma >= minimo   ❌ sotto il minimo accettato
                            _qv_checks = [
                                ("Snervamento", avg_y, ref_y, effective_ref_y, "MPa"),
                                ("Rottura", avg_u, ref_u, effective_ref_u, "MPa"),
                                ("Allungamento", avg_e, ref_e, effective_ref_e, "%"),
                            ]
                            _qv_parts, _qv_below, _qv_fail = [], [], []
                            for _nm, _avg, _cert, _min, _un in _qv_checks:
                                if _avg >= _cert:
                                    _qv_parts.append(f"✅ {_nm} {_avg:.1f} {_un} ≥ certificato {_cert:.1f}")
                                elif _avg >= _min:
                                    _qv_parts.append(f"⚠️ {_nm} {_avg:.1f} {_un} < certificato {_cert:.1f}, ma ≥ minimo {_min:.2f}")
                                    _qv_below.append(_nm.lower())
                                else:
                                    _qv_parts.append(f"❌ {_nm} {_avg:.1f} {_un} < minimo accettato {_min:.2f}")
                                    _qv_fail.append(_nm.lower())
                            detail_txt = "  \n".join(_qv_parts)   # una riga per valore
                            # [END CLAUDE FIX QV1] -------------------------------------------------------------------
                            if avg_y >= ref_y and avg_u >= ref_u and avg_e >= ref_e:
                                new_status_val = QS_VERIFIED   # [CLAUDE FIX B9] codice nel database, scritta da QS_LABELS
                                result_kind, result_msg = "success", (f"**{QS_LABELS[QS_VERIFIED]}** — tutti i valori raggiungono "
                                                                      f"quelli del certificato del fornitore.  \n{detail_txt}")   # [CLAUDE FIX QV1]
                            elif avg_y >= effective_ref_y and avg_u >= effective_ref_u and avg_e >= effective_ref_e:
                                new_status_val = QS_CONDITIONAL   # [CLAUDE FIX B9]
                                result_kind, result_msg = "info", (f"**{QS_LABELS[QS_CONDITIONAL]}** — sotto il certificato ma entro "
                                                                   f"la tolleranza ({stress_allowance_mpa:.0f} MPa / {elong_allowance_pct:.0f} % "
                                                                   f"dell'allungamento): {', '.join(_qv_below)}.  \n{detail_txt}")   # [CLAUDE FIX QV1]
                            else:
                                new_status_val = QS_REJECTED   # [CLAUDE FIX B9]
                                result_kind, result_msg = "error", (f"**{QS_LABELS[QS_REJECTED]}** — sotto il minimo accettato: "
                                                                    f"{', '.join(_qv_fail)}.  \n{detail_txt}")   # [CLAUDE FIX QV1]
                            
                            # [CLAUDE FIX QV2] -----------------------------------------------------------------------
                            # Stato deciso dall'utente (richiesta 14/12/2026). Prima lo stato calcolato qui sopra veniva
                            # salvato SUBITO nel database. Ora il calcolo PROPONE lo stato e NON salva: prove, medie, esito
                            # proposto e dettaglio restano in sessione (qv_pending); sotto il form compaiono i pulsanti
                            # Verificato / Verificato con riserva / Non conforme e solo il clic su uno di questi salva
                            # (blocco QV2 dopo il form). La regola di calcolo della proposta (B1/B2/QV1) non cambia.
                            # [CLAUDE FIX A6] con lo stato vengono salvate le 3 prove, le medie, i riferimenti del
                            # certificato e le tolleranze usate (esito, scelta, motivazione e data aggiunti al salvataggio).
                            lab_tests_payload = {
                                "tests": [
                                    {"yield_mpa": float(t1_y), "uts_mpa": float(t1_u), "elong_pct": float(t1_e)},
                                    {"yield_mpa": float(t2_y), "uts_mpa": float(t2_u), "elong_pct": float(t2_e)},
                                    {"yield_mpa": float(t3_y), "uts_mpa": float(t3_u), "elong_pct": float(t3_e)},
                                ],
                                "avg": {"yield_mpa": round(avg_y, 2), "uts_mpa": round(avg_u, 2), "elong_pct": round(avg_e, 2)},
                                "cert_ref": {"yield_mpa": ref_y, "uts_mpa": ref_u, "elong_pct": ref_e},
                                "allowance": {"stress_mpa": stress_allowance_mpa, "elong_pct": elong_allowance_pct,
                                              "elong_mode": "relative", "elong_min_pct": round(effective_ref_e, 2)},   # [CLAUDE FIX B1b]
                            }
                            st.session_state["qv_pending"] = {
                                "id": int(selected_qv_id), "proposed": new_status_val, "kind": result_kind,
                                "msg": result_msg, "detail": detail_txt, "payload": lab_tests_payload,
                                "avg": (float(avg_y), float(avg_u), float(avg_e)),
                            }
                            st.session_state.pop(f"qv_reason_{selected_qv_id}", None)   # motivazione vuota a ogni nuovo calcolo
                            # [END CLAUDE FIX QV2] -------------------------------------------------------------------
                        
                # [CLAUDE FIX QV2] scelta dello stato da parte dell'utente -------------------------------------------
                # Dopo "Calculate Averages & Evaluate Status": esito proposto (non salvato) + tre pulsanti di scelta.
                # Il pulsante dello stato proposto è evidenziato e marcato "(proposto)". Se lo stato scelto è diverso da
                # quello proposto la motivazione è obbligatoria. Nel database (lab_tensile_json) vengono salvati lo stato
                # scelto ("result"), quello proposto ("proposed_result"), "manual_override" e "reason".
                # Coil senza valori di certificato: la verifica resta bloccata (B2), i pulsanti non compaiono.
                _qv_pend = st.session_state.get("qv_pending")
                if _qv_pend and _qv_pend.get("id") == int(selected_qv_id) and cert_values_ok:
                    _qv_prop = _qv_pend["proposed"]
                    {"success": st.success, "info": st.info, "error": st.error}[_qv_pend["kind"]](
                        "**Esito proposto dal calcolo (non ancora salvato):**  \n" + _qv_pend["msg"])
                    st.markdown("**Decidi lo stato del coil** (verrà salvato insieme alle 3 prove):")
                    qv_reason = st.text_input(
                        "Motivazione (obbligatoria se scegli uno stato diverso da quello proposto)",
                        key=f"qv_reason_{selected_qv_id}",
                        placeholder="es. A% del certificato misurato su A80, prova interna su A50")
                    _qv_choice = None
                    for _qv_col, _qv_code in zip(st.columns(3), (QS_VERIFIED, QS_CONDITIONAL, QS_REJECTED)):
                        _qv_btn_label = QS_LABELS[_qv_code] + (" (proposto)" if _qv_code == _qv_prop else "")
                        with _qv_col:
                            if st.button(_qv_btn_label, key=f"qv_choose_{_qv_code}_{selected_qv_id}", width="stretch",
                                         type="primary" if _qv_code == _qv_prop else "secondary"):
                                _qv_choice = _qv_code
                    if st.button("Annulla (non salvare)", key=f"qv_cancel_{selected_qv_id}"):
                        st.session_state.pop("qv_pending", None)
                        st.rerun()
                    if _qv_choice is not None:
                        _qv_reason = (qv_reason or "").strip()
                        _qv_override = _qv_choice != _qv_prop
                        if _qv_override and not _qv_reason:
                            st.error("Hai scelto uno stato diverso da quello proposto dal calcolo: scrivi la motivazione "
                                     "e premi di nuovo il pulsante. Nulla è stato salvato.")
                        else:
                            _qv_payload = dict(_qv_pend["payload"])
                            _qv_payload.update({
                                "result": _qv_choice, "proposed_result": _qv_prop, "manual_override": _qv_override,
                                "reason": _qv_reason, "date": time.strftime("%Y-%m-%d %H:%M"),
                            })
                            _qv_avg_y, _qv_avg_u, _qv_avg_e = _qv_pend["avg"]
                            with conn.session as s:
                                s.execute(
                                    text("""
                                        UPDATE materials SET
                                            quality_status = :qstat,
                                            lab_tensile_json = CAST(:lab_json AS JSONB),
                                            lab_yield_avg_mpa = :avg_y,
                                            lab_uts_avg_mpa = :avg_u,
                                            lab_elong_avg_pct = :avg_e,
                                            lab_test_date = NOW()
                                        WHERE id = :id
                                    """),
                                    {
                                        "qstat": _qv_choice, "lab_json": json.dumps(_qv_payload),
                                        "avg_y": _qv_avg_y, "avg_u": _qv_avg_u, "avg_e": _qv_avg_e,
                                        "id": int(selected_qv_id)
                                    }
                                )
                                s.commit()
                            _qv_saved_msg = f"**Stato salvato: {QS_LABELS[_qv_choice]}**"
                            if _qv_override:
                                _qv_saved_msg += (f" — scelta manuale (proposta del calcolo: {QS_LABELS[_qv_prop]}).  \n"
                                                  f"Motivazione: {_qv_reason}")
                            elif _qv_reason:
                                _qv_saved_msg += f" — come proposto dal calcolo.  \nMotivazione: {_qv_reason}"
                            else:
                                _qv_saved_msg += " — come proposto dal calcolo."
                            _qv_saved_msg += "  \n" + _qv_pend["detail"]
                            _qv_kind = {QS_VERIFIED: "success", QS_CONDITIONAL: "info", QS_REJECTED: "error"}[_qv_choice]
                            st.session_state["qv_last_result"] = (int(selected_qv_id), _qv_kind, _qv_saved_msg)   # [CLAUDE FIX A5]
                            st.session_state.pop("qv_pending", None)
                            st.toast(f"Stato salvato: {QS_LABELS[_qv_choice]}", icon="💾")
                            st.rerun()
                # [END CLAUDE FIX QV2] ----------------------------------------------------------------------------------

        else:
            st.info("No batches available for quality verification.")


#########################################################################################################################################################

#########################################################################################################################################################
##############################################  AREA COMPONENTS WAREHOUSE PAGE ##########################################################################
# [CLAUDE FIX HOME4] Nomi interni allineati al nome a video "Area Components Warehouse" (decisione utente 01/12/2026):
# pagina "COMP_WAREHOUSE" (prima "area_crush"), sezione 'COMP' (prima 'CRUSH'), chiavi dei campi "comp_..." (prima
# "crush_..."), variabili comp_df / edited_comp_df (prima crush_df / edited_crush_df).
elif st.session_state.current_page == "COMP_WAREHOUSE":
    if st.button("← Return to Central Portal"):
        st.session_state.current_page = "HOME"
        st.session_state.selected_material = None
        st.rerun()

    st.markdown("""
        <style>
            /* 1. Scale up all standard form inputs, text areas, labels, and text */
            .stTextInput input, .stTextArea textarea, label, .stMarkdown p, .stRadio label {
                font-size: 18px !important;
            }
            
            /* 2. Target Streamlit Data Editor canvas/grid text */
            canvas {
                font-size: 16px !important;
            }

            /* 3. Force headers to be larger */
            div[data-testid="stDataEditor"] th, div[data-testid="stDataEditor"] [role="columnheader"] {
                font-size: 17px !important;
                font-weight: bold !important;
            }
            
            /* 4. Force the first data column cells to align left */
            div[data-testid="stDataEditor"] td:nth-child(2), 
            div[data-testid="stDataEditor"] th:nth-child(2) {
                text-align: left !important;
            }
        </style>
    """, unsafe_allow_html=True)

    # [CLAUDE FIX HOME3] Pagina rinominata "Area Components Warehouse" (richiesta utente 01/12/2026; prima "Area Crush",
    # scritto come testo normale). Ora è un titolo come nelle altre pagine. Rinominate anche le scritte della pagina
    # ("Crush" -> "Component(s)"); restano invariati i nomi interni (current_page "area_crush", hub_section 'CRUSH',
    # chiavi dei widget "crush_...") per non toccare database e dati già salvati. -> Rinominati poi con HOME4.
    st.header("Area Components Warehouse")   # [CLAUDE FIX COMP2] richiesta utente: tolto "— Metals Family" e carattere più piccolo (st.header invece di st.title)
    st.markdown("<hr style='margin: 0 0 1rem 0;'>", unsafe_allow_html=True)   # [CLAUDE FIX UI4] linea sotto il titolo, come in R&D e Production

    comp_df = fetch_cloud_materials(family=st.session_state.active_family, hub_section=LOC_COMP)
    allowed_cols = ['id', 'family', 'hub_section', 'grade', 'lotto_number', 'codice', 'description', 'quantity', 'rd_notes']
    existing_cols = [c for c in allowed_cols if c in comp_df.columns]
    comp_df = comp_df[existing_cols]

    col1, col2 = st.columns([2, 2])
    with col1:
        search_codice = st.text_input("🔍 Search by Code", placeholder="Enter codice to filter...")   
    if search_codice and not comp_df.empty:
        comp_df = comp_df[comp_df['codice'].astype(str).str.contains(search_codice, case=False, na=False)]
    st.markdown("#### 📋 Components Batch Queue & Quantities")   # [CLAUDE FIX HOME3] prima "Crush Batch Queue & Quantities"
    # [CLAUDE FIX COMP1] -------------------------------------------------------------------------------------------
    # Pulsante "Save Changes to Database" attivo SOLO quando nella tabella ci sono modifiche non salvate (celle
    # cambiate, righe aggiunte o cancellate); dopo il salvataggio torna disattivato. Decisione utente 01/12/2026.
    # Prima era sempre attivo e la scritta blu restava uguale anche senza nulla da salvare.
    # - La chiave della tabella ha un numero di versione (comp_editor_ver) che aumenta dopo ogni salvataggio, dopo
    #   "Add Component Record" e dopo l'import .txt: così le modifiche già salvate non restano "in sospeso" e non
    #   vengono riapplicate sui dati ricaricati.
    # - I messaggi di esito (salvataggio, nuovo componente, import) sono mostrati qui dopo il riavvio della pagina:
    #   prima sparivano subito per lo st.rerun().
    comp_editor_key = f"comp_data_editor_{st.session_state.setdefault('comp_editor_ver', 0)}"
    _comp_state = st.session_state.get(comp_editor_key) or {}
    comp_pending = bool(_comp_state.get("edited_rows") or _comp_state.get("added_rows") or _comp_state.get("deleted_rows"))
    _comp_msg = st.session_state.pop("comp_last_msg", None)
    if _comp_msg:
        # [CLAUDE FIX COMP4] messaggio verde che sparisce da solo dopo circa 4 secondi (richiesta utente 01/12/2026):
        # riquadro con lo stesso aspetto di st.success e animazione CSS di dissolvenza; alla prima interazione
        # successiva (qualsiasi clic che aggiorna la pagina) non viene più mostrato. Prima restava fisso.
        st.markdown(
            "<style>@keyframes compMsgFade {0%, 80% {opacity: 1; max-height: 120px;}"
            " 100% {opacity: 0; max-height: 0; padding-top: 0; padding-bottom: 0; margin: 0;}}</style>"
            "<div style='background-color: rgba(33, 195, 84, 0.1); color: rgb(23, 114, 51); border-radius: 0.5rem;"
            " padding: 1rem; margin-bottom: 1rem; overflow: hidden;"
            " animation: compMsgFade 5s ease-in forwards;'>"
            f"✅ {html.escape(_comp_msg)}</div>", unsafe_allow_html=True)
    _comp_skip = st.session_state.pop("comp_import_skipped", None)   # [CLAUDE FIX COMP5] righe .txt non importate
    if _comp_skip:
        st.warning(f"⚠️ {len(_comp_skip)} righe del file .txt NON importate:\n\n- " + "\n- ".join(_comp_skip))
    if comp_pending:
        st.warning("✏️ There are unsaved changes in the table: click 'Save Changes to Database' to save them.")
    else:
        st.info(" Edit quantities and notes directly in the table below: 'Save Changes to Database' becomes active "
                "when there are changes to save.")
    # [END CLAUDE FIX COMP1] ---------------------------------------------------------------------------------------
    if not comp_df.empty:
        comp_df = comp_df.reset_index(drop=True)
        comp_df.insert(0, "No.", (comp_df.index + 1).astype(str))
        # [CLAUDE FIX COMP5] Quantity mostrata come numero intero (nel database è testo): valori non validi -> cella vuota,
        # da correggere prima di salvare.
        if "quantity" in comp_df.columns:
            comp_df["quantity"] = pd.array([_comp_qty(q) for q in comp_df["quantity"]], dtype="Int64")
        edited_comp_df = st.data_editor(
            comp_df,
            column_order=["No.", "grade", "lotto_number", "codice", "description", "quantity", "rd_notes"],
            column_config={
                "id": None,
                "family": None,
                "hub_section": None,
                "No.": st.column_config.NumberColumn("ID.", disabled=True, width="small"),
                # [CLAUDE FIX COMP4] colonna Grade con elenco a discesa (stesso elenco GR1); nell'elenco restano anche
                # i grade "fuori norma" già presenti nella tabella, così le righe esistenti non perdono il valore.
                # Un nuovo grade fuori norma si inserisce dal form sottostante (voce "Altro (fuori norma)").
                "grade": st.column_config.SelectboxColumn(
                    "Grade", options=STEEL_GRADE_OPTIONS + sorted(
                        {str(g) for g in comp_df["grade"].dropna() if str(g).strip() and str(g) not in STEEL_GRADE_OPTIONS}),
                    required=True),
                "lotto_number": "Lotto Padre",
                "codice": "Codice",
                "description": "Description",
                # [CLAUDE FIX COMP5] intero >= 1, obbligatorio (prima testo libero)
                "quantity": st.column_config.NumberColumn("Quantity", min_value=COMP_QTY_MIN, step=1, format="%d", required=True),
                "rd_notes": "Note"
            },
            hide_index=True,
            num_rows="dynamic",
            key=comp_editor_key   # [CLAUDE FIX COMP1] chiave con versione (prima "comp_data_editor")
        )
        if st.button("💾 Save Changes to Database", type="primary", disabled=not comp_pending):   # [CLAUDE FIX COMP1]
            # [CLAUDE FIX COMP5] controllo della Quantity di tutte le righe prima di salvare: se una riga non è valida
            # non si salva nulla e si indicano le righe da correggere.
            _bad_rows = [f"riga {i + 1} ({_comp_codice(r.get('codice')) or 'senza codice'})"
                         for i, (_, r) in enumerate(edited_comp_df.iterrows()) if _comp_qty(r.get('quantity')) is None]
            if _bad_rows:
                st.error(f"Quantity mancante o non valida (serve un numero intero ≥ {COMP_QTY_MIN}): " + ", ".join(_bad_rows)
                         + ". Nessuna modifica salvata.")
            else:
                with conn.session as s:
                    current_ui_ids = []
                    for _, row in edited_comp_df.iterrows():
                        row_id = row.get('id')
                        if pd.notna(row_id):
                            current_ui_ids.append(int(row_id))
                            s.execute(
                                text("""
                                    UPDATE materials 
                                    SET grade = :grade, 
                                        lotto_number = :lotto_number, 
                                        codice = :codice, 
                                        description = :description, 
                                        quantity = :quantity, 
                                        rd_notes = :rd_notes
                                    WHERE id = :id
                                """),
                                {
                                    "grade": row.get('grade'),
                                    "lotto_number": row.get('lotto_number'),
                                    "codice": _comp_codice(row.get('codice')),   # [CLAUDE FIX COMP5] maiuscolo
                                    "description": row.get('description'),
                                    "quantity": str(_comp_qty(row.get('quantity'))),   # [CLAUDE FIX COMP5] intero
                                    "rd_notes": row.get('rd_notes'),
                                    "id": row_id
                                }
                            )
                        else:
                            s.execute(
                                text("""
                                    INSERT INTO materials (family, hub_section, grade, lotto_number, codice, description, quantity, rd_notes)
                                    VALUES (:family, :hub_section, :grade, :lotto_number, :codice, :description, :quantity, :rd_notes)
                                """),
                                {
                                    "family": st.session_state.active_family,
                                    "hub_section": LOC_COMP,   # [CLAUDE FIX HOME4] prima "CRUSH"
                                    "grade": row.get('grade'),
                                    "lotto_number": row.get('lotto_number'),
                                    "codice": _comp_codice(row.get('codice')),   # [CLAUDE FIX COMP5] maiuscolo
                                    "description": row.get('description'),
                                    "quantity": str(_comp_qty(row.get('quantity'))),   # [CLAUDE FIX COMP5] intero
                                    "rd_notes": row.get('rd_notes')
                                }
                            )
                    original_ids = comp_df['id'].dropna().astype(int).tolist()
                    deleted_ids = [rid for rid in original_ids if rid not in current_ui_ids]
                    for del_id in deleted_ids:
                        s.execute(
                            text("DELETE FROM materials WHERE id = :id"),
                            {"id": del_id}
                        )
                    s.commit()
                # [CLAUDE FIX COMP1] messaggio mostrato dopo il riavvio; nuova versione della tabella (nessuna modifica in sospeso)
                st.session_state["comp_last_msg"] = "Components Warehouse data updated and deletions synchronized successfully!"   # [CLAUDE FIX HOME3] prima "Area Crush data updated..."
                st.session_state["comp_editor_ver"] += 1
                st.rerun()
    else:
        st.warning("No component records found for this family.")   # [CLAUDE FIX HOME3] prima "No crush records..."
    st.write("---")

    st.markdown(" 📥 Manual Entry or .txt Batch Import")
    entry_mode = st.radio("Entry Method", ["Manual Form", "Upload .txt File"], horizontal=True, key="comp_mode")
    if entry_mode == "Manual Form":
        # [CLAUDE FIX COMP3] ----------------------------------------------------------------------------------------
        # Grade scelto dall'elenco a discesa degli acciai (stesso elenco del Manual Form del Production Hub, GR1:
        # norme UNI EN 10025-2 / 10149-2 + "Altro (fuori norma)"). Richiesta utente 01/12/2026.
        # Il grade è obbligatorio: senza scelta (o con "Altro" senza nome) il componente non viene salvato.
        # Per non perdere i dati scritti in caso di errore il form non si svuota più da solo (clear_on_submit=False):
        # dopo un salvataggio riuscito viene svuotato cambiando la versione delle chiavi (comp_form_ver), come B17.
        cfv = st.session_state.setdefault("comp_form_ver", 0)
        with st.form(f"comp_manual_form_{cfv}", clear_on_submit=False):
            c1, c2 = st.columns(2)
            with c1:
                g_in = _grade_select("Grade", key=f"comp_g_{cfv}")   # [CLAUDE FIX COMP3] prima st.text_input("Grade")
                # [CLAUDE FIX COMP5] Codice salvato in maiuscolo; Quantity intera >= 1 e obbligatoria (prima testo libero)
                cod_in = st.text_input("Codice", key=f"comp_cod_{cfv}", help="Salvato sempre in MAIUSCOLO.")
                qty_in = st.number_input("Quantity", min_value=COMP_QTY_MIN, value=None, step=1, format="%d",
                                         key=f"comp_qty_{cfv}", placeholder=f"intero ≥ {COMP_QTY_MIN}")
            with c2: 
                lp_in = st.text_input("Lotto Padre", key=f"comp_lp_{cfv}")
                desc_in = st.text_input("Description", key=f"comp_desc_{cfv}")
                
            note_in = st.text_area("Note", key=f"comp_note_{cfv}")                        
            comp_submit = st.form_submit_button("Add Component Record")   # [CLAUDE FIX HOME3] prima "Add Crush Record"
            if comp_submit and not g_in:
                st.error(f"Grade mancante: scegli un acciaio dall'elenco oppure scrivi il nome nel campo '{GRADE_OTHER}'.")
            elif comp_submit and _comp_qty(qty_in) is None:   # [CLAUDE FIX COMP5] Quantity obbligatoria
                st.error(f"Quantity mancante: inserisci un numero intero ≥ {COMP_QTY_MIN}.")
            elif comp_submit:
                # [END CLAUDE FIX COMP3] -------------------------------------------------------------------------------
                with conn.session as s:
                    s.execute(
                        text("""
                            INSERT INTO materials (family, hub_section, grade, lotto_number, codice, description, quantity, rd_notes)
                            VALUES (:family, :hub_section, :grade, :lotto_number, :codice, :description, :quantity, :rd_notes)
                        """),
                        {
                            "family": st.session_state.active_family,
                            "hub_section": LOC_COMP,   # [CLAUDE FIX HOME4] prima "CRUSH"
                            "grade": g_in,
                            "lotto_number": lp_in,
                            "codice": _comp_codice(cod_in),   # [CLAUDE FIX COMP5] maiuscolo
                            "description": desc_in,
                            "quantity": str(_comp_qty(qty_in)),   # [CLAUDE FIX COMP5] intero
                            "rd_notes": note_in
                        }
                    )
                    s.commit()
                st.session_state["comp_last_msg"] = "New component record added"   # [CLAUDE FIX HOME3] prima "New crush part record added"; [COMP1] mostrato dopo il riavvio
                st.session_state["comp_editor_ver"] = st.session_state.get("comp_editor_ver", 0) + 1   # [CLAUDE FIX COMP1]
                st.session_state["comp_form_ver"] = cfv + 1   # [CLAUDE FIX COMP3] svuota il form al prossimo caricamento
                st.rerun()
                
    elif entry_mode == "Upload .txt File":
        if "uploader_reset_counter" not in st.session_state:
            st.session_state["uploader_reset_counter"] = 0
        txt_file = st.file_uploader(
            "Upload Components .txt File",   # [CLAUDE FIX HOME3] prima "Upload Crush .txt File"
            type=["txt"], 
            key=f"comp_txt_{st.session_state['uploader_reset_counter']}"
        )
        
        if txt_file is not None:
            content = txt_file.getvalue().decode("utf-8")
            st.text_area("File Content Preview", content, height=120)
            if st.button("Import .txt to Components Warehouse"):   # [CLAUDE FIX HOME3] prima "Import .txt to Crush Database"
                # [CLAUDE FIX COMP5] codice in maiuscolo; righe con Quantity non intera / < 1 / mancante NON importate
                # ed elencate dopo l'import (prima venivano importate così com'erano). Righe con meno di 5 campi:
                # saltate come prima, ora anche elencate.
                _txt_skipped, _txt_ok = [], 0
                with conn.session as s:
                    for _ln, line in enumerate(content.splitlines(), start=1):
                        if line.strip():
                            parts = line.split(",")
                            if len(parts) < 5:
                                _txt_skipped.append(f"riga {_ln}: meno di 5 campi")
                                continue
                            if _comp_qty(parts[4]) is None:
                                _txt_skipped.append(f"riga {_ln} ({parts[2].strip().upper() or 'senza codice'}): Quantity '{parts[4].strip()}' non valida")
                                continue
                            _txt_ok += 1
                            s.execute(
                                text("""
                                    INSERT INTO materials (family, hub_section, grade, lotto_number,  codice, description, quantity, rd_notes)
                                    VALUES (:family, :hub_section, :grade, :lotto_number, :codice, :description, :quantity, :rd_notes)
                                """),
                                {
                                    "family": st.session_state.active_family,
                                    "hub_section": LOC_COMP,   # [CLAUDE FIX HOME4] prima "CRUSH"
                                    "grade": parts[0].strip(),
                                    "lotto_number": parts[1].strip(),
                                    "codice": _comp_codice(parts[2]),   # [CLAUDE FIX COMP5] maiuscolo
                                    "description": parts[3].strip(),
                                    "quantity": str(_comp_qty(parts[4])),   # [CLAUDE FIX COMP5] intero
                                    "rd_notes": parts[5].strip() if len(parts) > 5 else ""
                                }
                            )
                    s.commit()      
                st.session_state["uploader_reset_counter"] += 1
                st.session_state["comp_last_msg"] = f"TXT file imported into Area Components Warehouse: {_txt_ok} righe importate."   # [CLAUDE FIX HOME3] prima "...into Area Crush!"; [COMP1]; [COMP5] numero di righe
                st.session_state["comp_import_skipped"] = _txt_skipped   # [CLAUDE FIX COMP5] mostrate dopo il riavvio
                st.session_state["comp_editor_ver"] = st.session_state.get("comp_editor_ver", 0) + 1   # [CLAUDE FIX COMP1]
                st.rerun()