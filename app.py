from flask import Flask, send_from_directory, request, jsonify, session, redirect, url_for, render_template_string
import os
import random
import json
import time
import re
import unicodedata
from functools import wraps
from urllib.parse import quote
import math
from bingo_song_starts import SongNotFoundError, save_song_start
from bingo_creation import BingoCreator, CreationBusyError
from bingo_catalog_editor import CatalogChangedError, read_catalog, save_catalog
import bingo_maintenance

app = Flask(__name__, static_folder='.', static_url_path='')

@app.before_request
def protect_bingo_trash():
    if request.path.lstrip('/').replace('\\', '/').split('/')[0].casefold() == 'bingo-trash':
        return 'No disponible', 404

# --- CONFIGURACIÓN DE SEGURIDAD ---
app.secret_key = 'clave_secreta_super_segura_para_la_fiesta'  # Necesario para las sesiones
APP_PASSWORD = "kaputdraconis"  # <--- ¡CAMBIA ESTO POR TU CONTRASEÑA!

# --- CONFIGURACIÓN DE ARCHIVOS ---
RANKING_FILE = os.path.join('juegos', 'banderas', 'ranking.json')
MUSIC_RANKING_FILE = os.path.join('juegos', 'en-una-nota', 'music_ranking.json')
RULETAS_FOLDER = 'ruleta'
RULETAS_FILE = os.path.join(RULETAS_FOLDER, 'ruletas.json')



# ==========================================
# 0. LÓGICA DE AUTENTICACIÓN (LOGIN)
# ==========================================

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        if request.form.get('password') == APP_PASSWORD:
            session['logged_in'] = True
            return redirect(url_for('index'))
        else:
            error = "Contraseña incorrecta."
    
    # Intenta leer el archivo login.html, si no existe usa uno básico
    try:
        with open('login.html', 'r', encoding='utf-8') as f:
            return render_template_string(f.read(), error=error)
    except FileNotFoundError:
        return f"""
        <form method="post">
            <p style="color:red">{error if error else ''}</p>
            <input type="password" name="password" placeholder="Contraseña">
            <button type="submit">Entrar</button>
        </form>
        """

@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect(url_for('login'))

# ==========================================
# 1. LÓGICA DE RANKINGS (MÚSICA Y BANDERAS)
# ==========================================

@app.route('/api/music/ranking', methods=['GET', 'POST'])
def handle_music_ranking():
    if not os.path.exists(MUSIC_RANKING_FILE):
        try:
            os.makedirs(os.path.dirname(MUSIC_RANKING_FILE), exist_ok=True)
            initial_data = {"15": [], "30": [], "50": []}
            with open(MUSIC_RANKING_FILE, 'w') as f:
                json.dump(initial_data, f)
        except OSError as e:
            return jsonify({"error": str(e)}), 500

    if request.method == 'GET':
        try:
            with open(MUSIC_RANKING_FILE, 'r') as f:
                data = json.load(f)
            return jsonify(data)
        except Exception:
            return jsonify({"15": [], "30": [], "50": []})

    if request.method == 'POST':
        new_entry = request.json
        mode = str(new_entry.get('mode', '15'))
        try:
            with open(MUSIC_RANKING_FILE, 'r') as f:
                data = json.load(f)
            if mode not in data: data[mode] = []
            data[mode].append({
                "teamName": new_entry.get('teamName'),
                "score": new_entry.get('score'),
                "date": new_entry.get('date')
            })
            data[mode].sort(key=lambda x: x.get('score', 0), reverse=True)
            data[mode] = data[mode][:10]
            with open(MUSIC_RANKING_FILE, 'w') as f:
                json.dump(data, f, indent=4)
            return jsonify(data)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

@app.route('/api/ranking', methods=['GET', 'POST'])
def handle_ranking():
    if not os.path.exists(RANKING_FILE):
        try:
            os.makedirs(os.path.dirname(RANKING_FILE), exist_ok=True)
            with open(RANKING_FILE, 'w') as f: json.dump([], f)
        except OSError: return jsonify([])

    if request.method == 'GET':
        try:
            with open(RANKING_FILE, 'r') as f: data = json.load(f)
            data.sort(key=lambda x: x.get('points', 0), reverse=True)
            return jsonify(data)
        except Exception: return jsonify([])

    if request.method == 'POST':
        new_score = request.json
        try:
            with open(RANKING_FILE, 'r') as f: data = json.load(f)
            data.append(new_score)
            data.sort(key=lambda x: x.get('points', 0), reverse=True)
            data = data[:50] 
            with open(RANKING_FILE, 'w') as f: json.dump(data, f, indent=4)
            return jsonify(data)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

# ==========================================
# 2. LÓGICA DEL JUEGO: EL IMPOSTOR (ONLINE)
# ==========================================

game_state = {
    "phase": "lobby",
    "players": [],
    "theme": "",
    "secret_word": "",
    "impostors": [],
    "winner": None,
    "starting_player": ""
}

def get_player(name):
    return next((p for p in game_state["players"] if p["name"] == name), None)

@app.route('/api/join', methods=['POST'])
def join_game():
    data = request.json
    name = data.get('name', '').strip().upper()
    icon = data.get('icon')
    if game_state['phase'] != 'lobby': return jsonify({"error": "Partida ya iniciada"}), 400
    if get_player(name): return jsonify({"error": "Nombre ya en uso"}), 400
    new_player = {
        "name": name, "icon": icon, "role": "crew",
        "is_dead": False, "votes": 0, "vote_target": None
    }
    game_state['players'].append(new_player)
    return jsonify({"success": True})

@app.route('/api/tv/state', methods=['GET'])
def get_tv_state():
    public_players = [{"name": p["name"], "icon": p["icon"], "is_dead": p["is_dead"], 
                       "votes": p["votes"] if game_state['phase'] == 'voting' else 0} 
                      for p in game_state['players']]
    return jsonify({
        "phase": game_state['phase'], "theme": game_state['theme'],
        "players": public_players, "winner": game_state['winner'],
        "starting_player": game_state.get('starting_player', ''),
        "secret_word": game_state['secret_word'] if game_state['phase'] == 'result' else None
    })

@app.route('/api/player/status', methods=['GET'])
def get_player_status():
    name = request.args.get('name', '').upper()
    player = get_player(name)
    if not player: return jsonify({"error": "Jugador no encontrado"}), 404
    return jsonify({
        "phase": game_state['phase'], "role": player['role'], "is_dead": player['is_dead'],
        "secret_word": game_state['secret_word'],
        "impostor_partners": game_state['impostors'] if player['role'] == 'impostor' else []
    })

@app.route('/api/start', methods=['POST'])
def start_game():
    data = request.json
    impostor_count = int(data.get('impostorCount', 1))
    
    theme = data.get('theme', 'DESCONOCIDO')
    secret_word = data.get('secretWord', '???')

    if len(game_state['players']) < 3:
        return jsonify({"error": "⚠️ Se necesitan mínimo 3 jugadores para empezar."}), 400

    game_state['theme'] = theme.upper()
    game_state['secret_word'] = secret_word.upper()
    game_state['phase'] = 'playing'
    game_state['winner'] = None
    game_state['impostors'] = []

    players = game_state['players']
    random.shuffle(players) 
    
    for p in players:
        p['is_dead'] = False
        p['votes'] = 0
        p['role'] = 'crew'
        p['vote_target'] = None

    actual_impostors_count = min(impostor_count, len(players) - 1)
    for i in range(actual_impostors_count):
        players[i]['role'] = 'impostor'
        game_state['impostors'].append(players[i]['name'])
    
    if players:
        game_state['starting_player'] = random.choice(players)['name']

    return jsonify({"success": True})

@app.route('/api/vote/start', methods=['POST'])
def start_voting():
    game_state['phase'] = 'voting'
    for p in game_state['players']: p['votes'] = 0; p['vote_target'] = None
    return jsonify({"success": True})

@app.route('/api/vote/cast', methods=['POST'])
def cast_vote():
    target = get_player(request.json.get('target'))
    if target and not target['is_dead']:
        target['votes'] += 1
        return jsonify({"success": True})
    return jsonify({"error": "Voto inválido"}), 400

@app.route('/api/vote/resolve', methods=['POST'])
def resolve_votes():
    living_players = [p for p in game_state['players'] if not p['is_dead']]
    if not living_players: return jsonify({"error": "Nadie vivo"})
    sorted_players = sorted(living_players, key=lambda x: x['votes'], reverse=True)
    most_voted = sorted_players[0]
    
    eliminated = None
    if len(sorted_players) > 1 and sorted_players[1]['votes'] == most_voted['votes']:
        eliminated = None
    elif most_voted['votes'] > 0:
        most_voted['is_dead'] = True
        eliminated = most_voted['name']

    winner = check_win_condition()
    game_state['phase'] = 'result' if winner else 'playing'
    game_state['winner'] = winner
    return jsonify({"eliminated": eliminated, "winner": winner})

def check_win_condition():
    crew_alive = sum(1 for p in game_state['players'] if not p['is_dead'] and p['role'] == 'crew')
    impostors_alive = sum(1 for p in game_state['players'] if not p['is_dead'] and p['role'] == 'impostor')
    if impostors_alive == 0: return "crew"
    if impostors_alive >= crew_alive: return "impostor"
    return None

@app.route('/api/reset', methods=['POST'])
def reset_game():
    game_state.update({"phase": "lobby", "winner": None, "impostors": [], "theme": "", 
                       "secret_word": "", "starting_player": ""})
    for p in game_state['players']:
        p.update({"is_dead": False, "votes": 0, "role": "crew", "vote_target": None})
    return jsonify({"success": True})

@app.route('/api/kick', methods=['POST'])
def kick_player():
    if game_state['phase'] != 'lobby': return jsonify({"error": "Prohibido durante partida"}), 403
    name = request.json.get('name', '').strip().upper()
    game_state['players'] = [p for p in game_state['players'] if p['name'] != name]
    if name in game_state['impostors']: game_state['impostors'].remove(name)
    return jsonify({"success": True})

# ==========================================
# 2B. LÓGICA DEL JUEGO: SCATTERGORIES (ONLINE)
# ==========================================

SCATTER_DURATION_SECONDS = 180
SCATTER_LETTERS = list("ABCDEFGHIJKLMNOPRSTW")

SCATTER_TOPIC_SETS = [
    {
        "name": "Clasico Fiesta",
        "topics": [
            "Comida o bebida",
            "Animal",
            "Pelicula o serie",
            "Ciudad o pais",
            "Profesion",
            "Algo que hay en una cocina",
            "Marca famosa",
            "Cancion o artista musical",
            "Objeto de papeleria",
            "Deporte o equipo"
        ]
    },
    {
        "name": "Cultura Pop",
        "topics": [
            "Personaje de ficcion",
            "Videojuego",
            "Superheroe o villano",
            "Actor o actriz",
            "Plataforma o red social",
            "Influencer o creador",
            "Podcast o programa",
            "Saga de peliculas",
            "Cancion viral",
            "Marca tecnologica"
        ]
    },
    {
        "name": "Vida Diaria",
        "topics": [
            "Cosa que llevas en la mochila",
            "Algo que esta en un bano",
            "Algo que compras en supermercado",
            "Cosa para limpiar",
            "Prenda de ropa",
            "Algo que huele bien",
            "Objeto de oficina",
            "Excusa para llegar tarde",
            "Cosa que haces por la manana",
            "Regalo tipico"
        ]
    },
    {
        "name": "Viajes y Mundo",
        "topics": [
            "Pais",
            "Ciudad turistica",
            "Comida internacional",
            "Monumento famoso",
            "Aerolinea",
            "Cosa que metes en la maleta",
            "Souvenir",
            "Idioma",
            "Medio de transporte",
            "Actividad de vacaciones"
        ]
    },
    {
        "name": "Ninos y Familia",
        "topics": [
            "Juguete",
            "Dibujo animado",
            "Cuento infantil",
            "Juego de patio",
            "Animal de granja",
            "Cosa que hay en un cole",
            "Asignatura",
            "Merienda",
            "Color",
            "Algo para una fiesta de cumple"
        ]
    }
]

scatter_state = {
    "phase": "lobby",
    "players": [],
    "round": 0,
    "topic_set_name": "",
    "topics": [],
    "letter": "",
    "round_started_at": 0.0,
    "round_duration": SCATTER_DURATION_SECONDS,
    "evaluations": {},
    "round_history": []
}

def scatter_get_player(name):
    return next((p for p in scatter_state["players"] if p["name"] == name), None)

def scatter_time_left():
    if scatter_state["phase"] != "playing":
        return 0
    elapsed = int(time.time() - scatter_state["round_started_at"])
    return max(0, scatter_state["round_duration"] - elapsed)

def scatter_sync_phase_from_time():
    if scatter_state["phase"] == "playing" and scatter_time_left() <= 0:
        scatter_state["phase"] = "review"

def scatter_public_players():
    return [
        {
            "name": p["name"],
            "emoji": p.get("emoji", "🙂"),
            "ready": p["ready"],
            "submitted": p["submitted"],
            "score": p["score"],
            "round_score": p["round_score"]
        }
        for p in scatter_state["players"]
    ]

def scatter_answer_progress():
    progress = {}
    topics_len = len(scatter_state["topics"])
    for topic_index in range(topics_len):
        entries = []
        for p in scatter_state["players"]:
            answer = p["answers"][topic_index] if topic_index < len(p["answers"]) else ""
            if (answer or "").strip():
                entries.append({
                    "name": p["name"],
                    "emoji": p.get("emoji", "🙂")
                })
        progress[str(topic_index)] = entries
    return progress

def scatter_normalize_answer(value):
    base = (value or "").strip().lower()
    if not base:
        return ""
    # Elimina tildes y simbolos para comparar respuestas equivalentes.
    base = unicodedata.normalize('NFKD', base)
    base = ''.join(ch for ch in base if not unicodedata.combining(ch))
    base = re.sub(r'[^a-z0-9\s]', ' ', base)
    base = re.sub(r'\s+', ' ', base).strip()
    return base

def scatter_duplicate_suggestions():
    suggestions = {}
    topics_len = len(scatter_state["topics"])
    if topics_len == 0:
        return suggestions

    for topic_index in range(topics_len):
        grouped = {}
        for p in scatter_state["players"]:
            answer = p["answers"][topic_index] if topic_index < len(p["answers"]) else ""
            normalized = scatter_normalize_answer(answer)
            if not normalized:
                continue
            grouped.setdefault(normalized, []).append(p["name"])

        duplicate_names = []
        for names in grouped.values():
            if len(names) > 1:
                duplicate_names.extend(names)

        if duplicate_names:
            topic_key = str(topic_index)
            suggestions[topic_key] = {}
            for player_name in duplicate_names:
                suggestions[topic_key][player_name] = "duplicate"

    return suggestions

def scatter_prepare_round(chosen_set, chosen_letter):
    scatter_state["phase"] = "playing"
    scatter_state["round"] += 1
    scatter_state["topic_set_name"] = chosen_set["name"]
    scatter_state["topics"] = chosen_set["topics"]
    scatter_state["letter"] = chosen_letter
    scatter_state["round_started_at"] = time.time()
    scatter_state["round_duration"] = SCATTER_DURATION_SECONDS
    scatter_state["evaluations"] = {}

    for p in scatter_state["players"]:
        p["submitted"] = False
        p["round_score"] = 0
        p["answers"] = scatter_default_answers()

def scatter_default_answers():
    return ["" for _ in range(10)]

def scatter_ensure_eval_slot(topic_index, player_name):
    topic_key = str(topic_index)
    if topic_key not in scatter_state["evaluations"]:
        scatter_state["evaluations"][topic_key] = {}
    if player_name not in scatter_state["evaluations"][topic_key]:
        scatter_state["evaluations"][topic_key][player_name] = {
            "result": "incorrect",
            "points": 0
        }

@app.route('/api/scattergories/state', methods=['GET'])
def scatter_state_view():
    scatter_sync_phase_from_time()
    return jsonify({
        "phase": scatter_state["phase"],
        "round": scatter_state["round"],
        "topic_set_name": scatter_state["topic_set_name"],
        "topics": scatter_state["topics"],
        "letter": scatter_state["letter"],
        "time_left": scatter_time_left(),
        "players": scatter_public_players(),
        "evaluations": scatter_state["evaluations"],
        "round_history": scatter_state["round_history"],
        "duplicate_suggestions": scatter_duplicate_suggestions(),
        "answer_progress": scatter_answer_progress()
    })

@app.route('/api/scattergories/player', methods=['GET'])
def scatter_player_view():
    scatter_sync_phase_from_time()
    name = request.args.get('name', '').strip().upper()
    player = scatter_get_player(name)
    if not player:
        return jsonify({"error": "Jugador no encontrado"}), 404

    return jsonify({
        "phase": scatter_state["phase"],
        "name": player["name"],
        "emoji": player.get("emoji", "🙂"),
        "ready": player["ready"],
        "submitted": player["submitted"],
        "score": player["score"],
        "round_score": player["round_score"],
        "answers": player["answers"],
        "topics": scatter_state["topics"],
        "topic_set_name": scatter_state["topic_set_name"],
        "letter": scatter_state["letter"],
        "time_left": scatter_time_left()
    })

@app.route('/api/scattergories/join', methods=['POST'])
def scatter_join():
    if scatter_state["phase"] != "lobby":
        return jsonify({"error": "La partida ya ha comenzado"}), 400

    data = request.json or {}
    name = data.get('name', '').strip().upper()
    emoji = (data.get('emoji', '🙂') or '🙂').strip()
    if not name:
        return jsonify({"error": "Nombre requerido"}), 400
    if len(name) > 14:
        return jsonify({"error": "Maximo 14 caracteres"}), 400
    if not all(ch.isalnum() or ch == ' ' for ch in name):
        return jsonify({"error": "Usa solo letras, numeros y espacios"}), 400
    if len(emoji) > 4:
        return jsonify({"error": "Emoji invalido"}), 400
    if scatter_get_player(name):
        return jsonify({"error": "Nombre ya en uso"}), 400

    scatter_state["players"].append({
        "name": name,
        "emoji": emoji,
        "ready": False,
        "submitted": False,
        "score": 0,
        "round_score": 0,
        "answers": scatter_default_answers()
    })
    return jsonify({"success": True})

@app.route('/api/scattergories/kick', methods=['POST'])
def scatter_kick():
    if scatter_state["phase"] != "lobby":
        return jsonify({"error": "Solo se puede expulsar en lobby"}), 403
    data = request.json or {}
    name = data.get('name', '').strip().upper()
    scatter_state["players"] = [p for p in scatter_state["players"] if p["name"] != name]
    return jsonify({"success": True})

@app.route('/api/scattergories/ready', methods=['POST'])
def scatter_ready():
    data = request.json or {}
    name = data.get('name', '').strip().upper()
    ready = bool(data.get('ready', True))
    player = scatter_get_player(name)
    if not player:
        return jsonify({"error": "Jugador no encontrado"}), 404
    if scatter_state["phase"] != "lobby":
        return jsonify({"error": "Solo puedes cambiar listo en lobby"}), 400

    player["ready"] = ready
    return jsonify({"success": True})

@app.route('/api/scattergories/start', methods=['POST'])
def scatter_start_round():
    if scatter_state["phase"] != "lobby":
        return jsonify({"error": "La partida ya esta en marcha"}), 400
    if len(scatter_state["players"]) < 2:
        return jsonify({"error": "Necesitas al menos 2 jugadores"}), 400
    if any(not p["ready"] for p in scatter_state["players"]):
        return jsonify({"error": "Todos deben marcar Estoy listo"}), 400

    chosen_set = random.choice(SCATTER_TOPIC_SETS)
    chosen_letter = random.choice(SCATTER_LETTERS)
    scatter_prepare_round(chosen_set, chosen_letter)

    return jsonify({
        "success": True,
        "letter": chosen_letter,
        "topic_set_name": chosen_set["name"],
        "topics": chosen_set["topics"]
    })

@app.route('/api/scattergories/answer', methods=['POST'])
def scatter_save_answer():
    scatter_sync_phase_from_time()
    data = request.json or {}
    name = data.get('name', '').strip().upper()
    topic_index = int(data.get('topicIndex', -1))
    answer = (data.get('answer', '') or '').strip()

    player = scatter_get_player(name)
    if not player:
        return jsonify({"error": "Jugador no encontrado"}), 404
    if scatter_state["phase"] != "playing":
        return jsonify({"error": "La ronda no esta activa"}), 400
    if topic_index < 0 or topic_index >= len(scatter_state["topics"]):
        return jsonify({"error": "Tema invalido"}), 400

    player["answers"][topic_index] = answer[:80]
    return jsonify({"success": True})

@app.route('/api/scattergories/submit', methods=['POST'])
def scatter_submit_player():
    scatter_sync_phase_from_time()
    data = request.json or {}
    name = data.get('name', '').strip().upper()
    player = scatter_get_player(name)
    if not player:
        return jsonify({"error": "Jugador no encontrado"}), 404
    if scatter_state["phase"] not in ["playing", "review"]:
        return jsonify({"error": "No se puede enviar ahora"}), 400
    player["submitted"] = True
    return jsonify({"success": True})

@app.route('/api/scattergories/force-review', methods=['POST'])
def scatter_force_review():
    if scatter_state["phase"] != "playing":
        return jsonify({"error": "No hay ronda activa"}), 400
    scatter_state["phase"] = "review"
    return jsonify({"success": True})

@app.route('/api/scattergories/evaluate', methods=['POST'])
def scatter_evaluate_answer():
    if scatter_state["phase"] != "review":
        return jsonify({"error": "Solo se puede puntuar en revision"}), 400

    data = request.json or {}
    topic_index = int(data.get('topicIndex', -1))
    player_name = data.get('playerName', '').strip().upper()
    result = data.get('result', 'incorrect')

    points_by_result = {
        "incorrect": 0,
        "duplicate": 5,
        "correct": 10
    }
    if result not in points_by_result:
        return jsonify({"error": "Resultado invalido"}), 400
    if topic_index < 0 or topic_index >= len(scatter_state["topics"]):
        return jsonify({"error": "Tema invalido"}), 400

    player = scatter_get_player(player_name)
    if not player:
        return jsonify({"error": "Jugador no encontrado"}), 404

    scatter_ensure_eval_slot(topic_index, player_name)
    old_points = scatter_state["evaluations"][str(topic_index)][player_name]["points"]
    new_points = points_by_result[result]

    player["round_score"] += (new_points - old_points)
    scatter_state["evaluations"][str(topic_index)][player_name] = {
        "result": result,
        "points": new_points
    }

    return jsonify({"success": True, "round_score": player["round_score"]})

@app.route('/api/scattergories/finish', methods=['POST'])
def scatter_finish_round():
    if scatter_state["phase"] != "review":
        return jsonify({"error": "Solo puedes finalizar en revision"}), 400

    round_entry = {
        "round": scatter_state["round"],
        "letter": scatter_state["letter"],
        "topic_set_name": scatter_state["topic_set_name"],
        "scores": []
    }

    for p in scatter_state["players"]:
        p["score"] += p["round_score"]
        round_entry["scores"].append({
            "name": p["name"],
            "round_score": p["round_score"],
            "total_score": p["score"]
        })

    scatter_state["round_history"].append(round_entry)

    scatter_state["phase"] = "results"
    return jsonify({"success": True})

@app.route('/api/scattergories/next-round', methods=['POST'])
def scatter_next_round():
    if scatter_state["phase"] != "results":
        return jsonify({"error": "Solo disponible tras resultados"}), 400

    if len(scatter_state["players"]) < 2:
        return jsonify({"error": "Necesitas al menos 2 jugadores"}), 400

    chosen_set = random.choice(SCATTER_TOPIC_SETS)
    chosen_letter = random.choice(SCATTER_LETTERS)
    scatter_prepare_round(chosen_set, chosen_letter)

    return jsonify({
        "success": True,
        "letter": chosen_letter,
        "topic_set_name": chosen_set["name"],
        "topics": chosen_set["topics"]
    })

@app.route('/api/scattergories/new-round', methods=['POST', 'GET'])
def scatter_next_round_legacy():
    # Compatibilidad con clientes antiguos que siguen llamando /new-round.
    return scatter_next_round()

@app.route('/api/scattergories/end-game', methods=['POST'])
def scatter_end_game():
    if scatter_state["phase"] not in ["results", "review", "playing"]:
        return jsonify({"error": "No hay partida activa para terminar"}), 400

    # Si se termina durante review, consolidamos la ronda actual.
    if scatter_state["phase"] == "review":
        round_entry = {
            "round": scatter_state["round"],
            "letter": scatter_state["letter"],
            "topic_set_name": scatter_state["topic_set_name"],
            "scores": []
        }
        for p in scatter_state["players"]:
            p["score"] += p["round_score"]
            round_entry["scores"].append({
                "name": p["name"],
                "round_score": p["round_score"],
                "total_score": p["score"]
            })
        scatter_state["round_history"].append(round_entry)

    scatter_state["phase"] = "finished"

    return jsonify({"success": True})

@app.route('/api/scattergories/reset', methods=['POST'])
def scatter_full_reset():
    scatter_state.update({
        "phase": "lobby",
        "players": [],
        "round": 0,
        "topic_set_name": "",
        "topics": [],
        "letter": "",
        "round_started_at": 0.0,
        "round_duration": SCATTER_DURATION_SECONDS,
        "evaluations": {},
        "round_history": []
    })
    return jsonify({"success": True})

# ==========================================
# 3. LÓGICA DE BINGO Y OTROS
# ==========================================

bingo_command_queue = []
bingo_remote_state = None
bingo_remote_state_time = 0.0
bingo_creator = BingoCreator()


@app.route('/api/bingo/maintenance', methods=['GET', 'POST'])
def bingo_maintenance_api():
    if not session.get('logged_in'):
        return jsonify({"error": "Inicia sesion para gestionar bingos."}), 401
    if request.method == 'POST' and request.headers.get('Origin') and request.headers['Origin'] != request.host_url.rstrip('/'):
        return jsonify({"error": "Origen no permitido."}), 403
    try:
        if request.method == 'GET':
            result = bingo_maintenance.snapshot(app.root_path, request.args.get('kind'))
        else:
            if request.content_length and request.content_length > bingo_maintenance.MAX_UPLOAD + 1_000_000:
                return jsonify({"error": "El archivo supera el limite permitido."}), 413
            data = request.form if request.mimetype == 'multipart/form-data' else request.get_json(silent=True)
            if not isinstance(data, dict) and request.mimetype != 'multipart/form-data':
                return jsonify({"error": "Se esperaba un objeto JSON."}), 400
            kind = data.get('kind')
            action = data.get('action')
            with bingo_creator.lock:
                if bingo_creator.job and bingo_creator.job['status'] == 'running':
                    return jsonify({"error": "Espera a que termine la descarga antes de modificar archivos."}), 409
                if action == 'folder-create':
                    bingo_maintenance.create_folder(app.root_path, kind, data.get('folder'))
                    result = {"message": "Carpeta creada."}
                else:
                    result = bingo_maintenance.transaction(
                        app.root_path, kind, action, data.get('folder'), data.get('name'),
                        data.get('newName'), request.files.get('file'), data.get('trashId')
                    )
        response = jsonify(result)
        response.headers['Cache-Control'] = 'no-store'
        return response
    except (ValueError, UnicodeError) as error:
        return jsonify({"error": str(error)}), 400
    except (FileExistsError, FileNotFoundError) as error:
        return jsonify({"error": str(error)}), 409
    except OSError:
        app.logger.exception('Error en mantenimiento de bingos')
        return jsonify({"error": "No se pudo completar la operacion. Revisa los permisos y el espacio disponible."}), 500


@app.route('/api/bingo/catalog', methods=['GET', 'POST'])
def bingo_catalog():
    if not session.get('logged_in'):
        return jsonify({"error": "Inicia sesion para editar songs.js."}), 401
    catalog_path = os.path.join(app.root_path, 'js', 'songs.js')
    if request.method == 'POST':
        if request.headers.get('Origin') and request.headers['Origin'] != request.host_url.rstrip('/'):
            return jsonify({"error": "Origen no permitido."}), 403
        if request.content_length and request.content_length > 12500000:
            return jsonify({"error": "La peticion es demasiado grande."}), 413
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Se esperaba un objeto JSON."}), 400
    try:
        if request.method == 'GET':
            result = read_catalog(catalog_path)
        else:
            version = save_catalog(catalog_path, data.get('content'), data.get('version'))
            result = {"version": version, "backup": "js/songs.js.bak"}
    except CatalogChangedError as error:
        return jsonify({"error": str(error)}), 409
    except UnicodeError:
        app.logger.exception('El catalogo no contiene texto UTF-8 valido')
        return jsonify({"error": "songs.js debe contener texto UTF-8 valido."}), 400
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except OSError:
        app.logger.exception('No se pudo leer o guardar songs.js')
        return jsonify({"error": "No se pudo leer o guardar songs.js o su copia. Revisa los permisos."}), 500
    response = jsonify(result)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/api/bingo/creation', methods=['GET', 'POST'])
def bingo_creation():
    if not session.get('logged_in'):
        return jsonify({"error": "Inicia sesion para crear bingos."}), 401
    if request.method == 'GET':
        response = jsonify({"job": bingo_creator.snapshot()})
        response.headers['Cache-Control'] = 'no-store'
        return response
    if request.headers.get('Origin') and request.headers['Origin'] != request.host_url.rstrip('/'):
        return jsonify({"error": "Origen no permitido."}), 403
    if request.content_length and request.content_length > 512000:
        return jsonify({"error": "La lista es demasiado larga."}), 413
    try:
        job = bingo_creator.start(app.root_path, request.get_json(silent=True))
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except CreationBusyError as error:
        return jsonify({"error": str(error)}), 409
    except RuntimeError as error:
        app.logger.exception('No se pudo iniciar la creacion del bingo')
        return jsonify({"error": str(error)}), 503
    return jsonify({"job": job}), 202

@app.route('/api/bingo/song-start', methods=['POST'])
def bingo_save_song_start():
    if request.headers.get('Origin') and request.headers['Origin'] != request.host_url.rstrip('/'):
        return jsonify({"error": "Origen no permitido."}), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Se esperaba un objeto JSON."}), 400
    song_file = data.get('file')
    seconds = data.get('startTime')
    if (
        not isinstance(song_file, str) or not song_file
        or not isinstance(seconds, (int, float)) or isinstance(seconds, bool)
        or not math.isfinite(seconds) or seconds < 0
    ):
        return jsonify({"error": "La cancion y el segundo de inicio deben ser validos."}), 400
    seconds = round(seconds, 3)
    try:
        save_song_start(os.path.join(app.root_path, 'js', 'songs.js'), song_file, seconds)
    except SongNotFoundError:
        return jsonify({"error": "La cancion no existe en songs.js."}), 404
    except (OSError, ValueError, IndexError):
        app.logger.exception('No se pudo guardar el inicio de la cancion')
        return jsonify({"error": "No se pudo escribir el inicio en songs.js. Revisa el archivo y sus permisos."}), 500
    return jsonify({"file": song_file, "startTime": seconds})

@app.route('/api/bingo/sponsors', methods=['GET'])
def bingo_sponsors():
    images_path = os.path.join(app.root_path, 'assets', 'img')
    image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg', '.avif', '.bmp'}
    try:
        folders = []
        with os.scandir(images_path) as entries:
            directories = sorted(
                (entry for entry in entries if entry.is_dir(follow_symlinks=False)),
                key=lambda entry: (entry.name != 'estandar', entry.name.casefold())
            )
        if not any(directory.name == 'estandar' for directory in directories):
            app.logger.error('Falta la carpeta obligatoria assets/img/estandar')
            return jsonify({"error": "Falta la carpeta obligatoria assets/img/estandar."}), 500
        for directory in directories:
            sponsors = []
            with os.scandir(directory.path) as files:
                for image in sorted(files, key=lambda entry: entry.name.casefold()):
                    name, extension = os.path.splitext(image.name)
                    if image.is_file(follow_symlinks=False) and extension.lower() in image_extensions:
                        sponsors.append({
                            "name": name,
                            "img": f"img/{quote(directory.name, safe='')}/{quote(image.name, safe='')}"
                        })
            folders.append({"name": directory.name, "sponsors": sponsors})
        response = jsonify({"defaultFolder": "estandar", "folders": folders})
        response.headers['Cache-Control'] = 'no-store'
        return response
    except OSError:
        app.logger.exception('No se pudieron leer las carpetas de patrocinadores')
        return jsonify({"error": "No se pudieron leer las carpetas de patrocinadores."}), 500

@app.route('/api/bingo/send-command', methods=['POST'])
def bingo_send_command():
    bingo_command_queue.append(request.json.get('cmd'))
    return jsonify({"status": "ok"})

@app.route('/api/bingo/get-command', methods=['GET', 'POST'])
def bingo_get_command():
    global bingo_remote_state, bingo_remote_state_time
    if request.method == 'POST':
        state = request.get_json(silent=True)
        required_fields = {'songId', 'position', 'duration', 'paused', 'canSave', 'saveResult'}
        if not isinstance(state, dict) or not required_fields <= state.keys() or state.keys() - required_fields - {'result'}:
            return jsonify({"error": "Estado del reproductor no válido."}), 400
        song_id = state['songId']
        numbers = (state['position'], state['duration'])
        result = state['saveResult']
        bingo_result = state.get('result')
        if (
            (song_id is not None and (not isinstance(song_id, str) or not 1 <= len(song_id) <= 100))
            or any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) or value < 0 for value in numbers)
            or not isinstance(state['paused'], bool) or not isinstance(state['canSave'], bool)
            or (bingo_result is not None and (
                not isinstance(bingo_result, dict)
                or not {'number', 'rhyme'} <= bingo_result.keys()
                or bingo_result.keys() - {'number', 'rhyme', 'title', 'artist'}
                or isinstance(bingo_result.get('number'), bool)
                or not isinstance(bingo_result.get('number'), int)
                or not 1 <= bingo_result['number'] <= 90
                or not isinstance(bingo_result.get('rhyme'), str) or len(bingo_result['rhyme']) > 500
                or not isinstance(bingo_result.get('title', ''), str)
                or not isinstance(bingo_result.get('artist', ''), str)
            ))
            or (result is not None and (
                not isinstance(result, dict)
                or not isinstance(result.get('id'), str) or not 1 <= len(result['id']) <= 100
                or (result.get('pending') is not True and (
                    not isinstance(result.get('ok'), bool)
                    or not isinstance(result.get('message'), str) or len(result['message']) > 500
                ))
            ))
        ):
            return jsonify({"error": "Estado del reproductor no válido."}), 400
        bingo_remote_state = state
        bingo_remote_state_time = time.monotonic()
    cmd = bingo_command_queue.pop(0) if bingo_command_queue else None
    response = jsonify({"cmd": cmd})
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/api/bingo/remote-state', methods=['GET'])
def bingo_get_remote_state():
    state = bingo_remote_state if time.monotonic() - bingo_remote_state_time < 3 else None
    response = jsonify({"state": state})
    response.headers['Cache-Control'] = 'no-store'
    return response

# ==========================================
# 4. LÓGICA DE PULSADORES (BUZZER)
# ==========================================

buzzer_state = {
    "queue": [], "start_time": 0.0, "is_active": False, "valid_teams": [],
    "failed_teams": [], "devices": {}, "current_song_info": {"title": "Esperando...", "artist": ""},
    "remote_command": None
}

@app.route('/api/buzz/set_teams', methods=['POST'])
def set_buzzer_teams():
    buzzer_state['valid_teams'] = [t.strip().upper() for t in request.json.get('teams', [])]
    return jsonify({"success": True})

@app.route('/api/buzz/check_team', methods=['POST'])
def check_team_login():
    team = request.json.get('team', '').strip().upper()
    return jsonify({"valid": team in buzzer_state['valid_teams']})

@app.route('/api/buzz/heartbeat', methods=['POST'])
def buzzer_heartbeat():
    team = request.json.get('team'); dev_id = request.json.get('id')
    if team and dev_id:
        if team not in buzzer_state['devices']: buzzer_state['devices'][team] = {}
        buzzer_state['devices'][team][dev_id] = time.time()
    return jsonify({"status": "ok"})

def get_active_counts():
    now = time.time(); counts = {}
    for team, devices in list(buzzer_state['devices'].items()):
        active = {d: t for d, t in devices.items() if now - t < 5}
        buzzer_state['devices'][team] = active
        if active: counts[team] = len(active)
    return counts

@app.route('/api/host/set_song', methods=['POST'])
def set_song_info():
    buzzer_state['current_song_info'] = request.json
    return jsonify({"success": True})

@app.route('/api/host/action', methods=['POST'])
def host_action():
    buzzer_state['remote_command'] = request.json.get('action')
    return jsonify({"success": True})

@app.route('/api/host/status', methods=['GET'])
def host_status():
    winner = buzzer_state['queue'][0]['team'] if buzzer_state['queue'] else None
    return jsonify({"song": buzzer_state['current_song_info'], "winner": winner})

@app.route('/api/host/clear_command', methods=['POST'])
def clear_host_command():
    buzzer_state['remote_command'] = None
    return jsonify({"success": True})

@app.route('/api/buzz/reset', methods=['POST'])
def reset_buzzer():
    buzzer_state.update({"queue": [], "failed_teams": [], "is_active": True, 
                         "start_time": time.time(), "remote_command": None})
    return jsonify({"success": True})

@app.route('/api/buzz/fail', methods=['POST'])
def fail_buzzer_team():
    team = request.json.get('team')
    if team and team not in buzzer_state['failed_teams']: buzzer_state['failed_teams'].append(team)
    return jsonify({"success": True})

@app.route('/api/buzz/press', methods=['POST'])
def press_buzzer():
    if not buzzer_state['is_active']: return jsonify({"success": False, "status": "closed"})
    team = request.json.get('team')
    if team in buzzer_state['failed_teams']: return jsonify({"success": False, "status": "banned"})
    current_q = [x['team'] for x in buzzer_state['queue']]
    if team in current_q: return jsonify({"success": True, "position": current_q.index(team)+1, "time": 0})
    t = round(time.time() - buzzer_state['start_time'], 2)
    buzzer_state['queue'].append({"team": team, "time": t})
    return jsonify({"success": True, "position": len(buzzer_state['queue']), "time": t})

@app.route('/api/buzz/status', methods=['GET'])
def check_buzzer():
    return jsonify({"queue": buzzer_state['queue'], "connections": get_active_counts(),
                    "command": buzzer_state['remote_command']})

# ==========================================
# 5. SERVIDOR DE ARCHIVOS ESTÁTICOS (PROTEGIDOS)
# ==========================================

@app.route('/')
@login_required
def index():
    return send_from_directory('.', 'index.html')

@app.route('/presenter')
def presenter_ui(): return send_from_directory('en-una-nota', 'presenter.html')

@app.route('/buzzer')
def buzzer_ui(): return send_from_directory('en-una-nota', 'buzzer.html')

@app.route('/bingo/remote')
def bingo_remote_ui(): return send_from_directory('.', 'bingo/bingo-remote.html')

@app.route('/pasapalabra')
@login_required
def pasapalabra_ui():
    return send_from_directory('pasapalabra', 'pasapalabra.html')

@app.route('/pasapalabra/<path:filename>')
def serve_pasapalabra_assets(filename):
    # Protegemos solo si es HTML, dejamos pasar imágenes o scripts
    if filename.endswith('.html') and not session.get('logged_in'):
        return redirect(url_for('login'))
    return send_from_directory('pasapalabra', filename)

# RUTA GENÉRICA INTELIGENTE
# Permite cargar CSS/JS/IMG sin loguearse (para que el login se vea bien)
# pero bloquea HTML o carpetas si no estás autenticado.
@app.route('/<path:path>')
def serve_static(path):
    # Extensiones permitidas siempre (recursos)
    allowed_extensions = ('.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.ico', '.svg', '.woff', '.woff2', '.ttf', '.mp3', '.wav', '.json')
    
    # Si es un recurso, lo servimos sin preguntar
    if path.endswith(allowed_extensions):
        return send_from_directory('.', path)
    
    # Si es una página web (HTML o carpeta) y no hay sesión, al login
    if not session.get('logged_in'):
         return redirect(url_for('login'))
         
    return send_from_directory('.', path)


@app.route('/api/ruletas', methods=['GET', 'POST'])
def handle_ruletas():
    # Asegurar que la carpeta existe
    if not os.path.exists(RULETAS_FOLDER):
        os.makedirs(RULETAS_FOLDER)
        
    # Si el archivo no existe, crear uno vacío
    if not os.path.exists(RULETAS_FILE):
        with open(RULETAS_FILE, 'w', encoding='utf-8') as f:
            json.dump([], f)

    if request.method == 'GET':
        try:
            with open(RULETAS_FILE, 'r', encoding='utf-8') as f:
                return jsonify(json.load(f))
        except Exception:
            return jsonify([])

    if request.method == 'POST':
        try:
            data = request.json
            with open(RULETAS_FILE, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=4, ensure_ascii=False)
            return jsonify({"status" : "success"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500


# ==========================================
# 6. LÓGICA DEL JUEGO: PICTIONARY (ONLINE)
# ==========================================

import random
import json
import os

pictionary_state = {
    "teams": [],          # Lista de dicts: [{"name": "EQUIPO A", "score": 0}]
    "current_team": None,  # Nombre del equipo que dibuja
    "current_word": "",    # Palabra elegida al azar
    "canvas_image": "",    # Stream Base64 de la imagen del lienzo
    "phase": "lobby",      # "lobby" o "playing"
}

# Cargar la librería completa de 1000 palabras generada
WORDS_FILE = os.path.join('pictionary', 'words.json')
try:
    with open(WORDS_FILE, 'r', encoding='utf-8') as f:
        pictionary_words = json.load(f)
except Exception:
    pictionary_words = ["Mesa", "Gato", "Arbol", "Manzana", "Coche", "Avion", "Sol", "Luna", "Perro", "Casa"]

@app.route('/pictionary/tv')
def pictionary_tv_ui():
    return send_from_directory('pictionary', 'tv.html')

@app.route('/pictionary/mobile')
def pictionary_mobile_ui():
    return send_from_directory('pictionary', 'mobile.html')

pictionary_state = {
    "teams": [],
    "current_team": None,
    "current_word": "",
    "canvas_image": "",
    "phase": "lobby",
    "round_end_time": 0,  # NUEVO: Control del tiempo
    "time_limit": 120     # NUEVO: Límite por defecto
}

@app.route('/api/pictionary/state', methods=['GET'])
def get_pictionary_state():
    role = request.args.get('role', 'tv')
    
    # Calcular cuánto tiempo queda (si estamos jugando)
    time_left = 0
    if pictionary_state["phase"] == "playing":
        time_left = max(0, int(pictionary_state["round_end_time"] - time.time()))

    response_data = {
        "teams": pictionary_state["teams"],
        "current_team": pictionary_state["current_team"],
        "phase": pictionary_state["phase"],
        "time_left": time_left  # Enviamos el tiempo restante a los clientes
    }
    if role == 'mobile':
        response_data["current_word"] = pictionary_state["current_word"]
    return jsonify(response_data)

@app.route('/api/pictionary/set_teams', methods=['POST'])
def pictionary_add_team():
    name = request.json.get('name', '').strip().upper()
    if name and not any(t['name'] == name for t in pictionary_state["teams"]):
        pictionary_state["teams"].append({"name": name, "score": 0})
    return jsonify({"success": True})

@app.route('/api/pictionary/start_round', methods=['POST'])
def pictionary_start_round():
    if not pictionary_state["teams"]:
        return jsonify({"error": "No hay equipos"}), 400
        
    data = request.json or {}
    # Recogemos el tiempo configurado o usamos el que ya estaba guardado
    time_limit = int(data.get('timeLimit', pictionary_state.get('time_limit', 120)))
    pictionary_state["time_limit"] = time_limit
        
    pictionary_state["phase"] = "playing"
    pictionary_state["canvas_image"] = "" 
    pictionary_state["current_team"] = random.choice(pictionary_state["teams"])["name"]
    pictionary_state["current_word"] = random.choice(pictionary_words)
    # Establecemos el momento en el que se acaba el tiempo
    pictionary_state["round_end_time"] = time.time() + time_limit
    
    return jsonify({"success": True})
@app.route('/api/pictionary/score', methods=['POST'])
def pictionary_add_score():
    current_team_name = pictionary_state["current_team"]
    for team in pictionary_state["teams"]:
        if team["name"] == current_team_name:
            team["score"] += 1
            break
            
    # Al acertar: limpiamos lienzo y damos nueva palabra, 
    # pero el EQUIPO y el TIEMPO se mantienen.
    pictionary_state["canvas_image"] = ""
    pictionary_state["current_word"] = random.choice(pictionary_words)
    return jsonify({"success": True})

@app.route('/api/pictionary/end_game', methods=['POST'])
def pictionary_end_game():
    # NUEVO: Botón para abortar la partida y volver al lobby
    pictionary_state["phase"] = "lobby"
    pictionary_state["canvas_image"] = ""
    return jsonify({"success": True})


@app.route('/api/pictionary/change_word', methods=['POST'])
def pictionary_change_word():
    # Nueva ruta: Cambiar palabra sin puntuar y limpiar lienzo
    pictionary_state["canvas_image"] = ""
    pictionary_state["current_word"] = random.choice(pictionary_words)
    return jsonify({"success": True})

@app.route('/api/pictionary/reset', methods=['POST'])
def pictionary_reset_game():
    global pictionary_state
    pictionary_state = {
        "teams": [],
        "current_team": None,
        "current_word": "",
        "canvas_image": "",
        "phase": "lobby",
        "round_end_time": 0,
        "time_limit": 120
    }
    return jsonify({"success": True})
if __name__ == '__main__':
    port = 5002
    print(f"[*] SERVIDOR MULTIJUEGOS INICIADO EN PUERTO {port}")
    app.run(host='0.0.0.0', port=port, debug=True)