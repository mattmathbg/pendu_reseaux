# Compte-rendu — Mini-projet Réseaux (M1 Informatique)

## Conception et programmation d'un protocole applicatif au-dessus de TCP : *Jeu du Pendu en réseau*

| Champ | Information |
| :--- | :--- |
| **Formation / Module** | Master 1 Informatique — Module Réseaux |
| **Enseignant** | Minh Le |
| **Binôme** | Mattéo Mathis & Hugo Plontz |
| **Langage & Stack** | Python 3.11 / 3.12 (`asyncio`, `socket`, `ssl`, `CustomTkinter`, `pytest`), Docker |
| **Dépôt & CI/CD** | GitHub Actions (164 tests automatisés, image Docker multi-arch GHCR, exécutable Windows `Pendu.exe`) |

---

## Sommaire

| Section | Contenu principal | Fichiers clés |
| :--- | :--- | :--- |
| [1. Architecture client–serveur et modèle en couches](#1-architecture-clientserveur-et-modèle-en-couches) | Séparation des responsabilités, couches OSI/TCP-IP, UML | Ensemble du dépôt |
| [2. Conception du protocole applicatif](#2-conception-du-protocole-applicatif) | Service rendu, format JSON, catalogue des messages, séquences | `protocol/message.py`, `server/server.py` |
| [3. Flux TCP et Framing](#3-flux-tcp-et-framing) | Délimiteur `\n`, fragmentation, concaténation, borne `8192` o | `protocol/framing.py` |
| [4. Session applicative et machine à états](#4-session-applicative-et-machine-à-états) | `GameSession`, FSM solo & duel, matrice des transitions | `core/pendu.py`, `core/session.py`, `server/duel.py` |
| [5. Gestion des erreurs](#5-gestion-des-erreurs) | Erreurs transport vs applicatives, catalogue des codes `ERROR` | `core/exceptions.py`, `protocol/message.py`, `server/server.py` |
| [6. Serveur concurrent](#6-serveur-concurrent) | Boucle `asyncio`, sockets d'écoute/clients, tâches de fond | `server/server.py`, `server/dispatcher.py` |
| [7. Déconnexion, reprise de session et idempotence](#7-déconnexion-reprise-de-session-et-idempotence) | `RESUME`, TTL 60 s, `auth_token`, cache `request_id` | `core/session.py`, `server/server.py`, `client/connection.py` |
| [8. Extensions implémentées](#8-extensions-implémentées) | Duel 1v1, salons, chat temps réel, chrono 30 s, IPv4/IPv6, TLS, UDP, Docker | `server/duel.py`, `protocol/discovery.py`, `client/gui.py`, `Dockerfile` |
| [9. Qualité logicielle, choix techniques et axes d'amélioration](#9-qualité-logicielle-choix-techniques-et-axes-damélioration) | 164 tests `pytest`, choix techniques, passage hors-LAN et évolutions | `test/`, `.github/workflows/` |
| [10. Guide d'exécution et scénario de démonstration](#10-guide-dexécution-et-scénario-de-démonstration) | Commandes de lancement et scénario de démonstration | `server/server.py`, `client/gui.py`, `docker-compose.yml` |

---

## 1. Architecture client–serveur et modèle en couches

### 1.1 Objectif et séparation des responsabilités

Le projet ne se limite pas à la programmation d'un jeu du Pendu : il repose sur la conception d'un **véritable protocole applicatif structuré au-dessus de TCP**, avec une séparation stricte entre le moteur métier pur, la couche protocole/transport, le serveur autoritaire et le client graphique :

```text
pendu_reseaux/
├── core/                        # Couche Métier & Session (aucune dépendance socket)
│   ├── pendu.py                 # Moteur pur du Pendu (Pendu, GameState)
│   ├── session.py               # Cycle de vie de session (GameSession, SessionManager, persistance, idempotence)
│   ├── words.py                 # API trouve-mot.fr (27 catégories), normalisation Unicode et secours local
│   └── exceptions.py            # Exceptions métier (InvalidStateError, InvalidLetterError, LetterAlreadyTriedError)
├── protocol/                    # Couche Présentation, Framing & Découverte UDP
│   ├── message.py               # Format universel Message (JSON UTF-8), validation stricte, ProtocolError
│   ├── framing.py               # Découpage du flux TCP par '\n' (StreamFramer, MAX_MESSAGE_SIZE = 8192)
│   └── discovery.py             # Découverte LAN automatique UDP (Multicast IPv4/IPv6 + Broadcast)
├── server/                      # Serveur TCP/TLS asynchrone & arbitrage
│   ├── server.py                # Serveur asyncio dual-stack, TLS, dispatch, timeouts, push temps réel
│   ├── duel.py                  # Moteur de duel 1v1 (tour par tour, minuteur 30 s, forfait 60 s, revanche)
│   └── dispatcher.py            # Table de routage MessageDispatcher (type -> coroutine)
├── client/                      # Client TCP/TLS, contrôleur et IHM
│   ├── connection.py            # GameClient : socket TCP/TLS, framing, session.json, poll() non bloquant
│   ├── controller.py            # GameController : découplage strict entre IHM et transport réseau
│   └── gui.py                   # HangmanApp (CustomTkinter : Jeu, Duel 1v1, Chat global, Inspecteur réseau)
├── certs/                       # Certificat X.509 public (server.crt) ; server.key exclu de Git/Docker
├── test/                        # 164 tests unitaires, d'intégration et IHM (pytest + pytest-asyncio)
├── Dockerfile                   # Image serveur Python 3.11-slim multi-arch (linux/amd64, linux/arm64)
├── docker-compose.yml           # Stack Docker avec réseau bridge dual-stack IPv4/IPv6
├── docker-entrypoint.sh         # Bascule automatique en --no-tls si server.key non montée
└── run_client.py                # Point d'entrée pour le packaging Windows PyInstaller (Pendu.exe)
```

### 1.2 Correspondance avec le modèle OSI / TCP-IP

| Couche | Rôle dans le projet | Implémentation concrète |
| :--- | :--- | :--- |
| **Transport (L4)** | Flux d'octets fiable et ordonné point-à-point pour le jeu (**TCP IPv4/IPv6**, port `8888`) ; datagrammes sans connexion pour la découverte LAN (**UDP**, port `8889`). | `asyncio.start_server`, `socket.create_connection`, `socket.SOCK_DGRAM` |
| **Sécurité (sous-couche TLS)** | Chiffrement du canal TCP, intégrité des octets en transit et authentification cryptographique du serveur par certificat X.509. | `ssl.SSLContext` (`certs/server.crt`, `certs/server.key`, `CERT_REQUIRED`) |
| **Présentation & Framing (L6 / L4)** | Reconstruction des frontières de messages sur le flux TCP (`\n`, borne `8192` octets), sérialisation JSON UTF-8 et validation stricte du schéma. | `StreamFramer` ([protocol/framing.py](protocol/framing.py)), `Message` ([protocol/message.py](protocol/message.py)) |
| **Session (L5)** | Identification (`session_id` UUIDv4), preuve de reprise (`auth_token` comparé en temps constant), expiration par TTL (`60 s`), persistance disque, idempotence (`request_id`). | `GameSession`, `SessionManager` ([core/session.py](core/session.py)) |
| **Application (L7)** | Arbitrage autoritaire des règles du Pendu (solo et duel 1v1), minuteur par coup, gestion des salons et diffusion de messages de chat. | `Pendu` ([core/pendu.py](core/pendu.py)), `Duel` ([server/duel.py](server/duel.py)), `Server` ([server/server.py](server/server.py)) |

### 1.3 Diagramme d'architecture et de classes UML (état final)

> **Note sur les schémas joints au dépôt :** les fichiers [diagramme_uml_architecture.png](diagramme_uml_architecture.png) et [diagramme_machine_etats.svg](diagramme_machine_etats.svg) correspondent aux schémas initiaux de conception rédigés en début de projet (13 octobre). Les diagrammes Mermaid ci-dessous présentent l'architecture et les machines à états **exactes et à jour** du code final.

```mermaid
classDiagram
    class Pendu {
        -str secret_word
        -set~str~ guessed_letters
        -int max_errors
        -int current_errors
        -GameState state
        +guess(letter: str) bool
        +get_masked_word() str
        +is_finished() bool
        +abandon() None
    }

    class GameState {
        <<enumeration>>
        EN_COURS
        GAGNE
        PERDU
        ABANDONNE
    }

    class GameSession {
        +str session_id
        +str auth_token
        +str player_name
        +Optional~str~ room_id
        +Optional~Pendu~ game
        +Optional~Duel~ duel
        +str theme
        +bool is_connected
        +Optional~float~ disconnect_timestamp
        +float move_timeout
        +Optional~float~ last_move_timestamp
        +Optional~StreamWriter~ owner
        +Optional~dict~ last_response
        +handle_disconnect() None
        +reconnect(auth_token: str) bool
        +save_response(request_id, response, type, payload) None
        +get_cached_response(request_id, type, payload) Optional~bytes~
        +is_expired(timeout: float) bool
        +is_timed_out() bool
        +time_left() float
        +to_dict() dict
        +from_dict(data: dict)$ GameSession
    }

    class SessionManager {
        +dict~str, GameSession~ sessions
        +float timeout
        +Optional~str~ storage_path
        +create_session(player_name, move_timeout) GameSession
        +get_session(session_id) Optional~GameSession~
        +clean_expired_sessions() None
        +remove_session(session_id) None
        +save_sessions() None
        +load_sessions() None
    }

    class Duel {
        +str duel_id
        +list~GameSession~ players
        +str status
        +int turn_index
        +Pendu game
        +Optional~str~ winner
        +Optional~str~ reason
        +float move_timeout
        +set~str~ rematch_votes
        +add_player(session) None
        +play(session, letter: str) None
        +handle_turn_timeout(now) bool
        +request_rematch(session) bool
        +reset_for_rematch(secret_word) None
        +forfeit(leaver) bool
        +forfeit_if_absent(now) bool
        +to_payload() dict
    }

    class Message {
        +str type
        +int request_id
        +Optional~str~ session_id
        +dict payload
        +serialize() bytes
        +deserialize(data: bytes)$ Message
    }

    class StreamFramer {
        +bytearray buffer
        +bytes delimiter
        +feed(data: bytes) None
        +get_next_message() Optional~bytes~
        +frame(message: bytes) bytes
    }

    class MessageDispatcher {
        -dict~str, HandlerFunc~ _handlers
        +register(msg_type: str) Callable
        +dispatch(msg: Message, session: GameSession) Message
    }

    class DiscoveryServer {
        +int tcp_port
        +str server_name
        +int discovery_port
        +bool use_tls
        +str server_id
        +start() None
        +stop() None
    }

    class Server {
        +list~str~ host
        +int port
        +bool use_tls
        +float move_timeout
        +SessionManager sessions
        +MessageDispatcher dispatcher
        +dict~str, Duel~ duels
        +dict~str, Duel~ finished_duels
        +Optional~DiscoveryServer~ discovery_server
        +start() None
        +recv(reader, writer) None
        +send_message(writer, msg) None
        +check_turn_timeouts(now) None
        +check_duel_forfeits(now) None
    }

    class GameClient {
        +str host
        +int port
        +bool use_tls
        +Optional~socket~ sock
        +StreamFramer framer
        +int next_request_id
        +Optional~str~ session_id
        +Optional~str~ auth_token
        +list~dict~ inbox
        +connect() None
        +hello(player_name) Message
        +resume(session_id, auth_token) Message
        +new_game(player, category_id) Message
        +guess(letter) Message
        +create_duel(duel_id) Message
        +join_duel(duel_id) Message
        +rematch_duel(duel_id) Message
        +chat(text, scope) Message
        +quit_game() Message
        +poll() None
        +save_session(filepath) None
        +load_session(pseudo, filepath) bool
    }

    class GameController {
        +GameClient client
        +connect(endpoints, port, pseudo) Message
        +resume(endpoints, port) Message
        +new_game(category_id) Message
        +guess(letter) Message
        +poll() list~dict~
    }

    class HangmanApp {
        +GameClient client
        +GameController controller
        +discover_local_servers() None
        +play(letter) None
        +update_from_state(resp) None
    }

    Pendu --> GameState
    GameSession "1" o-- "0..1" Pendu : partie solo
    GameSession "0..2" -- "0..1" Duel : participe à
    Duel "1" *-- "1" Pendu : mot commun
    SessionManager "1" *-- "*" GameSession
    Server "1" *-- "1" SessionManager
    Server "1" *-- "1" MessageDispatcher
    Server "1" o-- "*" Duel
    Server "1" o-- "0..1" DiscoveryServer
    Server ..> StreamFramer : utilise
    Server ..> Message : sérialise/désérialise
    GameClient ..> StreamFramer : utilise
    GameClient ..> Message : sérialise/désérialise
    GameController "1" --> "1" GameClient
    HangmanApp "1" --> "1" GameController
```

---

## 2. Conception du protocole applicatif

### 2.1 Service rendu

1. **Quel service est rendu par le serveur ?**
   Le serveur héberge et arbitre de manière concurrente des **parties de Pendu solo** (avec choix de thème parmi 27 catégories) et des **duels 1 contre 1 au tour par tour** (avec système de revanche). Il gère également le cycle de vie des sessions (création, persistance, suspension et reprise après coupure réseau), applique un chronomètre autoritaire par coup (`30 s` par défaut), gère des salons et relaie des messages de chat en temps réel.

2. **Quelles opérations peut demander le client ?**
   Le client peut demander :
   - l'ouverture d'une session (`HELLO`) ou la reprise d'une session existante après déconnexion (`RESUME`) ;
   - le démarrage d'une manche solo avec catégorie et délai optionnels (`NEW_GAME`) ;
   - la création, la jonction et la revanche d'un duel 1v1 (`CREATE_DUEL`, `JOIN_DUEL`, `REMATCH_DUEL`) ;
   - la proposition d'une lettre en solo ou en duel (`LETTER`) ;
   - l'entrée/sortie d'un salon (`JOIN_ROOM`, `LEAVE_ROOM`) et l'envoi d'un message de chat (`CHAT`) ;
   - la clôture volontaire de la session (`QUIT`).

3. **Quelles réponses le serveur peut-il retourner ?**
   Le serveur retourne :
   - `WELCOME` (confirmation d'ouverture de session + délivrance de `session_id` et `auth_token`) ;
   - `STATE` (état complet de la partie solo, ou `status: "IDLE"` après reprise sans partie ; également envoyé en push `request_id = 0` en cas de timeout de tour) ;
   - `DUEL` (état courant d'un duel en réponse directe à `CREATE_DUEL`, `JOIN_DUEL`, `LETTER`, `REMATCH_DUEL` ou `RESUME`) ;
   - `DUEL_STATE` et `DUEL_END` (notifications temps réel poussées avec `request_id = 0` vers l'adversaire, ou réponse finale d'un coup décisif) ;
   - `ROOM` (confirmation d'entrée ou de sortie de salon) ;
   - `CHAT` (accusé de réception à l'expéditeur avec son `request_id`, et diffusion en push `request_id = 0` aux pairs) ;
   - `BYE` (confirmation de suppression de session) ;
   - `ERROR` (erreur applicative ou protocolaire normalisée contenant un `code` et un `message`).

4. **Quelles informations sont conservées par le serveur pendant une partie ?**
   Pour chaque `GameSession`, le serveur conserve en mémoire (et persiste dans `server_sessions.json` pour les sessions/parties solo) :
   - l'identité et la sécurité : `session_id`, `auth_token`, `player_name`, `room_id`, `owner` (`StreamWriter` TCP actif) ;
   - l'état de connexion : `is_connected`, `disconnect_timestamp` ;
   - l'état de la partie solo (`Pendu`) : `secret_word` (**jamais envoyé au client tant que la partie est `EN_COURS`**), `guessed_letters`, `max_errors` (`6`), `current_errors`, `state`, `theme` ;
   - la temporalité : `move_timeout` (`30.0 s` par défaut), `last_move_timestamp` ;
   - l'idempotence : `last_response` (triplet `request_id`, `request_type`, `request_payload` + réponse sérialisée) ;
   - en mode duel (`Duel`) : `duel_id`, `players`, `turn_index`, `status`, `game` (mot commun et erreurs communes), `winner`, `reason`, `move_timeout`, `last_move_timestamp`, `rematch_votes`.

5. **Qui fixe les règles du jeu : le client ou le serveur ?**
   **Exclusivement le serveur.** Le serveur est l'unique autorité sur le tirage du mot secret, le masquage (`_ E _ _ E`), la validité d'une lettre, le décompte des erreurs, l'expiration du chronomètre, l'alternance des tours en duel et les conditions de victoire, défaite, abandon ou forfait. Le client est un terminal d'affichage et de saisie qui ne reçoit le `secret_word` qu'une fois la partie terminée (`GAGNE`, `PERDU` ou `TERMINE`).

6. **Quelles vérifications doivent être réalisées côté serveur ?**
   - **Framing (`StreamFramer`) :** taille de trame bornée à `8192` octets (`MAX_MESSAGE_SIZE`).
   - **Syntaxe et typage (`Message.deserialize`) :** décodage UTF-8 valide, objet JSON (`dict`), présence obligatoire de `type` (`str`) et `request_id` (`int` strictement non booléen), `session_id` (`str | None`), `payload` (`dict`).
   - **Authentification et session (`_dispatch_message`, `_handle_resume`) :** présence d'une session attachée pour toute commande hors `HELLO`/`RESUME`, contrôle d'expiration TTL (`60 s`), vérification cryptographique en temps constant du jeton via `secrets.compare_digest(auth_token, self.auth_token)`.
   - **Machine à états :** interdiction d'un second `HELLO` sur connexion active, d'un `NEW_GAME` pendant une partie `EN_COURS`, d'un `LETTER` sans partie active ou sur partie terminée, d'un `CHAT` en `scope="room"` sans salon, d'un `JOIN_DUEL` sur un duel plein ou déjà engagé.
   - **Règles métier :** lettre alphabétique unique non encore essayée (`Pendu.guess`), vérification du tour de jeu en duel (`NOT_YOUR_TURN`), format du code de duel (`3` à `12` lettres ASCII A–Z), longueur du nom de salon (`1` à `20` car.) et du texte de chat (`1` à `200` car.), respect du délai `move_timeout`.

---

### 2.2 Définition des messages

#### Format universel des trames

Toutes les communications applicatives utilisent **JSON encodé en UTF-8**, terminé par un saut de ligne strict `\n`. Ce format a été retenu pour son typage natif (chaînes, entiers, booléens, listes, `null`), sa facilité de validation dans `Message.deserialize()` et sa lisibilité directe dans Wireshark ainsi que dans l'onglet **Réseau** du client.

```json
{
  "type": "STRING",
  "request_id": 1,
  "session_id": "UUID_V4_OU_NULL",
  "payload": {}
}
```

| Champ racine | Type | Obligatoire | Rôle |
| :--- | :--- | :---: | :--- |
| `type` | `str` | **Oui** | Identifie la commande (client → serveur) ou la nature de la réponse / notification (serveur → client). |
| `request_id` | `int` (non `bool`) | **Oui** | Corrèle requête et réponse et sert de clé d'idempotence (`>= 1` pour les clients ; `0` réservé aux pushs serveur et erreurs de framing). |
| `session_id` | `str \| null` | Facultatif (`null` par défaut) | Identifiant UUIDv4 de la session applicative. Obligatoire sur `RESUME` et renvoyé par le serveur dès `WELCOME`. |
| `payload` | `dict` | Facultatif (`{}` par défaut) | Paramètres spécifiques au type de message. |

#### Catalogue complet des messages Client → Serveur

| Type | Rôle | Champs `payload` obligatoires | Champs `payload` facultatifs | `session_id` requis | Réponse attendue | Erreurs possibles (`code`) |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `HELLO` | Ouvre une nouvelle session joueur | — | `player_name` (`str`, défaut `"Anonyme"`) | Non (`null`) | `WELCOME` | `INVALID_MESSAGE`, `INVALID_STATE` (session déjà active) |
| `RESUME` | Reprend une session suspendue après coupure TCP | `auth_token` (`str`) | — | **Oui** | `STATE` (solo ou `status: "IDLE"`) ou `DUEL` (si duel actif) | `INVALID_MESSAGE`, `UNKNOWN_SESSION`, `PLAYER_NOT_ALLOWED` |
| `NEW_GAME` | Démarre une nouvelle manche solo | — | `category_id` (`int`, `1..27`), `timeout` (`int \| float > 0`) | Oui (session active) | `STATE` (`status: "EN_COURS"`) | `UNKNOWN_SESSION`, `INVALID_STATE` (manche déjà en cours) |
| `LETTER` | Propose une lettre (en solo ou en duel) | `letter` (`str`, 1 lettre) | — | Oui | Solo : `STATE` ; Duel : `DUEL` ou `DUEL_END` (+ push `DUEL_STATE`/`DUEL_END` à l'adversaire) | `UNKNOWN_SESSION`, `INVALID_STATE`, `INVALID_LETTER`, `NOT_YOUR_TURN`, `TIMEOUT` |
| `CREATE_DUEL` | Crée un duel 1v1 en attente d'adversaire | — | `duel_id` (`str`, 3–12 lettres ASCII A–Z ; généré auto si absent) | Oui | `DUEL` (`status: "EN_ATTENTE"`) | `UNKNOWN_SESSION`, `INVALID_STATE`, `INVALID_DUEL_ID`, `DUEL_EXISTS` |
| `JOIN_DUEL` | Rejoint un duel existant par son code | `duel_id` (`str`) | — | Oui | `DUEL` (`status: "EN_COURS"`) + push `DUEL_STATE` (`request_id: 0`) au créateur | `UNKNOWN_SESSION`, `INVALID_STATE` (duel complet ou joueur déjà en duel) |
| `REMATCH_DUEL` | Vote pour relancer une revanche après un duel terminé | — | `duel_id` (`str`, défaut : dernier duel terminé) | Oui | `DUEL` (`TERMINE` avec `rematch_votes` si 1/2, ou `EN_COURS` si 2/2) + push `DUEL_STATE` | `UNKNOWN_SESSION`, `INVALID_STATE`, `DUEL_EXISTS` |
| `JOIN_ROOM` | Associe la session à un salon | `room` (`str`, 1–20 car.) | — | Oui | `ROOM` (`room_id`) | `UNKNOWN_SESSION`, `INVALID_MESSAGE` |
| `LEAVE_ROOM` | Quitte le salon courant | — | — | Oui | `ROOM` (`room_id: null`) | `UNKNOWN_SESSION` |
| `CHAT` | Envoie un message de chat | `text` (`str`, 1–200 car. après `.strip()`), `scope` (`"global" \| "room"`) | — | Oui | `CHAT` (accusé avec `request_id`) + push `CHAT` (`request_id: 0`) aux pairs | `UNKNOWN_SESSION`, `INVALID_MESSAGE`, `INVALID_STATE` (`scope="room"` sans salon) |
| `QUIT` | Clôture la session (abandon solo ou forfait immédiat en duel) | — | — | Oui | `BYE` (+ push `DUEL_END` à l'adversaire si duel actif) | `UNKNOWN_SESSION` |

#### Catalogue complet des messages Serveur → Client

| Type | `request_id` | Champs du `payload` | Rôle |
| :--- | :---: | :--- | :--- |
| `WELCOME` | `= requête` | `session_id`, `auth_token`, `player_name` | Confirme l'ouverture de session et remet les identifiants de reprise. |
| `STATE` | `= requête` ou `0` (push timeout) | `masked_word`, `errors_left`, `max_errors`, `used_letters`, `status`, `time_left`, `move_timeout`, `category` ; `+ secret_word` si partie terminée ; `+ turn_timed_out: true` en cas de timeout de tour. Si aucune manche après `RESUME` : `status: "IDLE"`, `message`. | Transmet l'état autoritaire de la partie solo. |
| `DUEL` | `= requête` | `duel_id`, `status` (`EN_ATTENTE \| EN_COURS \| TERMINE`), `players`, `turn`, `masked_word`, `errors_left`, `max_errors`, `used_letters`, `time_left`, `move_timeout` (`+ winner`, `reason`, `secret_word`, `rematch_votes` si `TERMINE`). | Réponse synchrone aux commandes duel (`CREATE_DUEL`, `JOIN_DUEL`, `LETTER`, `REMATCH_DUEL`, `RESUME`). |
| `DUEL_STATE` | `0` (push) | Identique à `DUEL` (`+ turn_timed_out: true` si expiration du tour) | Synchronise l'adversaire en temps réel sans requête préalable. |
| `DUEL_END` | `= requête` ou `0` (push) | Identique à `DUEL` avec `status: "TERMINE"`, `winner`, `reason` (`"victoire" \| "défaite" \| "forfait"`), `secret_word`, `rematch_votes` | Annonce la fin définitive d'une manche de duel aux deux joueurs. |
| `ROOM` | `= requête` | `room_id` (`str \| null`), `message` | Confirme l'entrée ou la sortie de salon. |
| `CHAT` | `= requête` (émetteur) ou `0` (push) | `player`, `scope`, `room_id`, `text` | Accuse réception à l'émetteur ou pousse le message aux destinataires. |
| `BYE` | `= requête` | `message`, `status` (`"ABANDONNE" \| "GAGNE" \| "PERDU" \| "TERMINE" \| null`) | Confirme la clôture définitive et la suppression de la session. |
| `ERROR` | `= requête` (ou `0` si erreur de framing/JSON) | `code`, `message` (et pour `TIMEOUT` : état complet de la manche + `turn_timed_out: true`) | Signale une erreur protocolaire ou applicative structurée. |

#### Exemples concrets de trames JSON échangées

**1. Ouverture de session (`HELLO` → `WELCOME`) :**
```json
{"type": "HELLO", "request_id": 1, "session_id": null, "payload": {"player_name": "Alice"}}
{"type": "WELCOME", "request_id": 1, "session_id": "9f8c...1a2b", "payload": {"session_id": "9f8c...1a2b", "auth_token": "3d4e...7c8d", "player_name": "Alice"}}
```

**2. Proposition d'une lettre en solo (`LETTER` → `STATE`) :**
```json
{"type": "LETTER", "request_id": 3, "session_id": "9f8c...1a2b", "payload": {"letter": "E"}}
{"type": "STATE", "request_id": 3, "session_id": "9f8c...1a2b", "payload": {"masked_word": "_ E _ E _ _", "errors_left": 5, "used_letters": ["A", "E"], "status": "EN_COURS", "max_errors": 6, "time_left": 30.0, "move_timeout": 30.0, "category": "Communication"}}
```

**3. Reprise après coupure (`RESUME` → `STATE`) :**
```json
{"type": "RESUME", "request_id": 4, "session_id": "9f8c...1a2b", "payload": {"auth_token": "3d4e...7c8d"}}
{"type": "STATE", "request_id": 4, "session_id": "9f8c...1a2b", "payload": {"masked_word": "_ E _ E _ _", "errors_left": 5, "used_letters": ["A", "E"], "status": "EN_COURS", "max_errors": 6, "time_left": 30.0, "move_timeout": 30.0, "category": "Communication"}}
```

**4. Erreur applicative (`ERROR`) :**
```json
{"type": "ERROR", "request_id": 5, "session_id": "9f8c...1a2b", "payload": {"code": "INVALID_LETTER", "message": "La lettre 'E' a déjà été essayée."}}
```

#### Diagrammes de séquence des échanges

**Scénario 1 — Cycle complet solo avec découverte UDP, TLS, coupure, reprise et idempotence :**

```mermaid
sequenceDiagram
    participant C as Client (GameClient)
    participant S as Serveur (asyncio + TLS)

    C->>S: UDP 8889 : {"type": "DISCOVER"} (Multicast/Broadcast)
    S-->>C: UDP Unicast : {"type": "OFFER", "tcp_port": 8888, "use_tls": true, ...}
    Note over C,S: Handshake TCP (8888) + TLS (épinglage certs/server.crt)
    C->>S: HELLO (req=1, player_name="Alice")
    S-->>C: WELCOME (req=1, session_id=S42, auth_token=T99)
    C->>S: NEW_GAME (req=2, session_id=S42, category_id=19)
    S-->>C: STATE (req=2, status="EN_COURS", masked_word="_ _ _ _ _", time_left=30.0)
    C->>S: LETTER (req=3, session_id=S42, letter="E")
    Note over S: Traite 'E' et met la réponse en cache (req=3)
    S--xC: Coupure TCP avant réception de STATE
    Note over S: Session S42 suspendue (TTL 60 s) + sauvegardée
    Note over C,S: Reconnexion TCP + TLS
    C->>S: RESUME (req=4, session_id=S42, auth_token=T99)
    S-->>C: STATE (req=4, progression intacte, timer réinitialisé)
    C->>S: LETTER (req=3, session_id=S42, letter="E") [retransmission]
    Note over S: Cache hit (req=3, LETTER, {"letter":"E"}) -> pas de recalcul
    S-->>C: STATE (req=3, réponse en cache)
    C->>S: QUIT (req=5, session_id=S42)
    S-->>C: BYE (req=5, status="ABANDONNE")
```

**Scénario 2 — Duel 1 contre 1 (tour par tour, push temps réel et revanche) :**

```mermaid
sequenceDiagram
    participant A as Joueur A (Créateur)
    participant S as Serveur (Duel)
    participant B as Joueur B (Adversaire)

    A->>S: CREATE_DUEL (req=2, duel_id="MATCH")
    S-->>A: DUEL (req=2, status="EN_ATTENTE", players=["Alice"])
    B->>S: JOIN_DUEL (req=2, duel_id="MATCH")
    S-->>A: [PUSH req=0] DUEL_STATE (status="EN_COURS", turn="Alice")
    S-->>B: DUEL (req=2, status="EN_COURS", turn="Alice")
    B->>S: LETTER (req=3, letter="A")
    S-->>B: ERROR (req=3, code="NOT_YOUR_TURN")
    A->>S: LETTER (req=3, letter="P")
    S-->>B: [PUSH req=0] DUEL_STATE (turn="Bob", masked_word="P _ _ _ _ _")
    S-->>A: DUEL (req=3, turn="Bob", masked_word="P _ _ _ _ _")
    Note over A,B: ... coups alternés jusqu'à la dernière lettre trouvée par Alice ...
    A->>S: LETTER (req=9, letter="N")
    S-->>B: [PUSH req=0] DUEL_END (winner="Alice", reason="victoire", secret_word="PYTHON")
    S-->>A: DUEL_END (req=9, winner="Alice", reason="victoire", secret_word="PYTHON")
    A->>S: REMATCH_DUEL (req=10, duel_id="MATCH")
    S-->>B: [PUSH req=0] DUEL_STATE (rematch_votes=["Alice"])
    S-->>A: DUEL (req=10, rematch_votes=["Alice"])
    B->>S: REMATCH_DUEL (req=9, duel_id="MATCH")
    S-->>A: [PUSH req=0] DUEL_STATE (status="EN_COURS", nouveau mot)
    S-->>B: DUEL (req=9, status="EN_COURS", nouveau mot)
```

---

## 3. Flux TCP et Framing

### 3.1 Problématique du flux d'octets TCP

TCP fournit un **flux d'octets continu** (*byte stream*) fiable et ordonné, mais ne préserve pas les frontières des appels `send()`. Deux envois consécutifs `send(m1)` et `send(m2)` peuvent arriver dans un seul `recv()` (messages concaténés), tandis qu'un unique message JSON peut être fragmenté sur plusieurs `recv()` successifs.

### 3.2 Mécanisme implémenté (`StreamFramer`, [protocol/framing.py](protocol/framing.py))

1. **Mécanisme choisi : délimiteur strict `\n` (`0x0A`) borné à `MAX_MESSAGE_SIZE = 8192` octets.**
   - `StreamFramer.frame(message)` ajoute simplement `b"\n"` à la suite des octets JSON.
   - **Absence d'ambiguïté :** `json.dumps()` échappe systématiquement tout caractère de saut de ligne présent dans une chaîne utilisateur en la séquence de deux caractères `\n` (`0x5C 0x6E`). L'octet brut `0x0A` ne peut donc apparaître qu'à la frontière exacte d'un message.
   - **Justification par rapport à l'en-tête de longueur sur 4 octets :** pour un protocole textuel JSON, le délimiteur `\n` (style NDJSON) conserve la lisibilité brute des trames dans Wireshark et dans l'onglet *Réseau* du client, tout en empêchant tout déni de service mémoire grâce au plafond strict de `8192` octets.

2. **Détection d'un message complet :**
   `StreamFramer.get_next_message()` appelle `delimiter_index = self.buffer.find(b"\n")`.
   - Si `delimiter_index == -1` : aucun message complet n'est prêt ; si `len(self.buffer) > 8192`, une `ProtocolError("Message trop long")` est levée immédiatement (sans attendre le `\n`), sinon la méthode retourne `None`.
   - Si `delimiter_index != -1` : si `delimiter_index > 8192`, `ProtocolError("Message trop long")` est levée ; sinon, les octets `bytes(self.buffer[:delimiter_index])` sont extraits et `del self.buffer[:delimiter_index + 1]` consomme exactement la trame et son délimiteur.

3. **Traitement de plusieurs messages reçus dans un même `recv()` (concaténation) :**
   Après chaque `framer.feed(chunk)`, le serveur (`Server.recv`) comme le client (`GameClient._process_buffered` et `_read_message`) appellent `framer.get_next_message()` dans une **boucle `while True:`** jusqu'à obtenir `None`. Chaque itération extrait exactement un message et laisse les suivants intacts dans `self.buffer`.
   *Exemple :* si `chunk = b'{"type":"HELLO",...}\n{"type":"NEW_GAME",...}\n'` :
   - Itération 1 : extrait `HELLO`, `buffer` contient désormais `b'{"type":"NEW_GAME",...}\n'`.
   - Itération 2 : extrait `NEW_GAME`, `buffer` devient `b''`.
   - Itération 3 : retourne `None` et rend la main au `read(4096)` suivant.

4. **Reconstitution d'un message reçu partiellement (fragmentation) :**
   Si `recv(4096)` ne livre que `b'{"type":"LET'`, `framer.feed(chunk)` l'ajoute en fin de `self.buffer` (`bytearray`). Comme `\n` est absent, `get_next_message()` renvoie `None` **sans vider le tampon**. Au `recv()` suivant (`b'TER","request_id":3,...}\n'`), `feed()` concatène le second fragment au premier, `\n` est détecté et le message complet est reconstitué à l'identique.
   - **Spécificité TLS côté client :** dans `GameClient.poll()`, OpenSSL peut avoir déjà déchiffré des octets dans son tampon interne alors que `select.select()` ne signale plus la socket OS comme lisible. Le client teste explicitement `hasattr(self.sock, "pending") and self.sock.pending() > 0` avant `select()`, garantissant qu'aucun message fragmenté ou concaténé ne reste bloqué dans OpenSSL.

---

## 4. Session applicative et machine à états

### 4.1 Représentation d'une session applicative

Une partie est portée par une **session applicative** (`GameSession`, gérée par `SessionManager` dans [core/session.py](core/session.py)), découplée de la connexion TCP éphémère :

- **Identité :** `session_id` (UUIDv4), `auth_token` (UUIDv4 secret), `player_name`, `room_id`.
- **État de jeu :** `game` (`Pendu` contenant `secret_word`, `guessed_letters`, `max_errors = 6`, `current_errors`, `state`), `theme` (catégorie du mot), et référence éventuelle `duel` (`Duel`).
- **Cycle de vie réseau :** `is_connected`, `disconnect_timestamp`, `owner` (`StreamWriter` courant), `move_timeout` (`30.0 s`), `last_move_timestamp`, `last_response`.
- **Persistance :** le serveur sérialise les sessions actives/suspendues (y compris l'état de la partie solo) dans `server_sessions.json` (`--sessions-file`) via `to_dict()` / `from_dict()` afin de survivre même à un redémarrage du serveur dans la fenêtre TTL de 60 s. Côté client, `session.json` mémorise `session_id`, `auth_token`, `last_seen` et `next_request_id` par pseudo.

### 4.2 Machines à états finis (FSM)

Pour plus de clarté, la dynamique du serveur est représentée par trois automates distincts correspondant aux trois couches d'état : la **session réseau**, la **partie solo** et le **duel 1v1**.

#### A. Cycle de vie de la session réseau (`GameSession`)

```mermaid
stateDiagram-v2
    direction LR
    [*] --> DECONNECTE
    DECONNECTE --> ACTIVE : HELLO -> WELCOME
    ACTIVE --> SUSPENDU : Coupure TCP (TTL 60 s)
    SUSPENDU --> ACTIVE : RESUME valide (< 60 s)
    SUSPENDU --> EXPIRE : Inactivité > 60 s
    ACTIVE --> [*] : QUIT -> BYE
    EXPIRE --> [*]
```

> Tant que la session reste dans l'état `ACTIVE` (ou `SUSPENDU` pendant la fenêtre de 60 s), l'avancement de la partie solo ou du duel est conservé intact.

#### B. Cycle de vie d'une partie solo (`Pendu`)

```mermaid
stateDiagram-v2
    [*] --> IDLE : Session ouverte
    IDLE --> EN_COURS : NEW_GAME -> STATE

    EN_COURS --> EN_COURS : LETTER / TIMEOUT (< 6 err.)
    EN_COURS --> GAGNE : Mot trouvé -> STATE
    EN_COURS --> PERDU : 6 erreurs
    EN_COURS --> ABANDONNE : QUIT -> BYE

    GAGNE --> EN_COURS : NEW_GAME
    PERDU --> EN_COURS : NEW_GAME
    GAGNE --> [*] : QUIT -> BYE
    PERDU --> [*] : QUIT -> BYE
    ABANDONNE --> [*]
```

> Depuis `IDLE`, `GAGNE` ou `PERDU`, le joueur peut également basculer vers un duel via `CREATE_DUEL` ou `JOIN_DUEL`.

#### C. Cycle de vie d'un duel 1v1 (`server/duel.py`)

```mermaid
stateDiagram-v2
    direction LR
    [*] --> EN_ATTENTE : CREATE_DUEL (J0)
    EN_ATTENTE --> EN_COURS : JOIN_DUEL (J1)
    EN_ATTENTE --> [*] : QUIT créateur

    EN_COURS --> EN_COURS : LETTER / TIMEOUT 30s
    EN_COURS --> TERMINE : Victoire / 6 err. / Forfait

    TERMINE --> TERMINE : 1er REMATCH_DUEL (1/2)
    TERMINE --> EN_COURS : 2e REMATCH_DUEL
```

### 4.3 Matrice des messages autorisés et refusés par état

| État de la connexion / session | Messages autorisés | Messages refusés (et code retourné) |
| :--- | :--- | :--- |
| **Non authentifié** (`current_session is None`) | `HELLO`, `RESUME` | Tout autre message → `UNKNOWN_SESSION` ; `RESUME` sans `session_id` → `INVALID_MESSAGE` ; inconnu/expiré → `UNKNOWN_SESSION` ; mauvais token → `PLAYER_NOT_ALLOWED` |
| **`IDLE`** (session ouverte, `game is None`, `duel is None`) | `NEW_GAME`, `CREATE_DUEL`, `JOIN_DUEL`, `REMATCH_DUEL`, `JOIN_ROOM`, `LEAVE_ROOM`, `CHAT`, `QUIT`, `RESUME` | `HELLO` → `INVALID_STATE` ; `LETTER` → `INVALID_STATE` |
| **Solo `EN_COURS`** | `LETTER`, `CREATE_DUEL`, `JOIN_DUEL`, `JOIN_ROOM`, `LEAVE_ROOM`, `CHAT`, `QUIT`, `RESUME` | `HELLO` → `INVALID_STATE` ; `NEW_GAME` → `INVALID_STATE` ; lettre invalide/déjà essayée → `INVALID_LETTER` |
| **Solo `GAGNE` / `PERDU`** | `NEW_GAME`, `CREATE_DUEL`, `JOIN_DUEL`, `JOIN_ROOM`, `LEAVE_ROOM`, `CHAT`, `QUIT`, `RESUME` | `HELLO` → `INVALID_STATE` ; `LETTER` → `INVALID_STATE` |
| **Duel `EN_ATTENTE`** | `JOIN_ROOM`, `LEAVE_ROOM`, `CHAT`, `QUIT`, `RESUME` | `LETTER` → `INVALID_STATE` ; `CREATE_DUEL` / `JOIN_DUEL` / `REMATCH_DUEL` → `INVALID_STATE` |
| **Duel `EN_COURS`** | `LETTER` (si c'est son tour), `JOIN_ROOM`, `LEAVE_ROOM`, `CHAT`, `QUIT` (forfait immédiat), `RESUME` | `LETTER` hors tour → `NOT_YOUR_TURN` ; `CREATE_DUEL` / `JOIN_DUEL` / `REMATCH_DUEL` → `INVALID_STATE` |
| **`SUSPENDU`** (socket fermée, TTL ≤ 60 s) | `RESUME` (sur nouvelle socket avec `session_id` + `auth_token`) | Toute commande métier sans `RESUME` préalable → `UNKNOWN_SESSION` |
| **Expiré** (> 60 s) ou après **`QUIT`** | `HELLO` (nouvelle session) | `RESUME` → `UNKNOWN_SESSION` |

---

## 5. Gestion des erreurs

### 5.1 Erreur de transport vs Erreur applicative

> **Principe fondamental :** *Une communication TCP peut fonctionner parfaitement alors que l'opération applicative échoue.*

| Critère | Erreur de transport (L4 / TLS) | Erreur applicative (L5–L7) |
| :--- | :--- | :--- |
| **Origine** | Rupture, blocage ou impossibilité d'établir le canal TCP/TLS. | Le canal TCP fonctionne et la trame complète est délivrée, mais son contenu ou l'action viole le protocole ou les règles du jeu. |
| **Exemples concrets** | `ConnectionError`, `ConnectionResetError`, `socket.timeout` (5 s), `OSError`, `ssl.SSLError`, `recv()` retournant `b""` (EOF). | Lettre invalide (`"12"`), lettre déjà tentée, `LETTER` sur partie terminée, `LETTER` hors tour en duel, mauvais `auth_token`, dépassement du délai de 30 s. |
| **Comportement serveur** | `Server.recv` entre dans `finally`, suspend la session (`handle_disconnect()`), sauvegarde `server_sessions.json`, arme le forfait duel si besoin et ferme le `StreamWriter`. | Le serveur construit et envoie un message JSON `ERROR` (`code` + `message`) et **maintient la connexion TCP ouverte** (seul le dépassement de `MAX_MESSAGE_SIZE` ferme la socket pour se protéger). |
| **Comportement client** | `GameClient` lève `ConnectionError` / `OSError` ; l'IHM ferme la socket, affiche « Déconnecté » et permet de reprendre la session en cliquant sur « Connexion ». | `HangmanApp._do()` intercepte `resp.type == "ERROR"`, affiche le motif (ou resynchronise l'état sur `TIMEOUT`) sans couper la session. |

### 5.2 Catalogue complet des codes d'erreur

Tous les messages d'erreur suivent la structure `{"type": "ERROR", "request_id": <int>, "session_id": <str|null>, "payload": {"code": "<CODE>", "message": "<description>"}}`. Le protocole définit **6 codes d'erreur de base** complétés par **4 codes** couvrant les duels et la tolérance aux pannes internes :

| Code | Périmètre | Déclencheur précis côté serveur |
| :--- | :---: | :--- |
| `INVALID_MESSAGE` | Protocole de base | Trame > `8192` octets (`StreamFramer`), UTF-8/JSON invalide, champ requis manquant ou mal typé (`Message.deserialize`), action inconnue dans `MessageDispatcher`, `session_id` absent sur `RESUME`, nom de salon hors `1..20` car., texte de chat hors `1..200` car. ou `scope` invalide. |
| `INVALID_STATE` | Protocole de base | Double `HELLO` sur connexion active ; `NEW_GAME` pendant une partie `EN_COURS` ; `LETTER` sans partie ou sur partie terminée ; `CHAT` en `scope="room"` sans salon ; `CREATE_DUEL`/`JOIN_DUEL`/`REMATCH_DUEL` invalide (déjà en duel, duel complet, adversaire déconnecté). |
| `INVALID_LETTER` | Protocole de base | Proposition ne contenant pas exactement une lettre alphabétique (`InvalidLetterError`) ou lettre déjà essayée (`LetterAlreadyTriedError`). |
| `UNKNOWN_SESSION` | Protocole de base | Commande authentifiée reçue sans session active ; `RESUME` vers un `session_id` inexistant ou expiré (> 60 s) ; `JOIN_DUEL` / `REMATCH_DUEL` vers un code inexistant. |
| `PLAYER_NOT_ALLOWED` | Protocole de base | `RESUME` avec un `auth_token` ne correspondant pas (comparaison `secrets.compare_digest`). |
| `TIMEOUT` | Protocole de base | `LETTER` reçu après expiration du délai de coup (`session.is_timed_out()`). Le serveur ajoute `+1` erreur (ou bascule en `PERDU` si `max_errors` atteint) et enrichit le payload `ERROR` avec l'état de jeu (`masked_word`, `errors_left`, `status`, `turn_timed_out`, `secret_word` si perdu). |
| `NOT_YOUR_TURN` | Extension A (Duel) | `LETTER` envoyé en duel par le joueur dont ce n'est pas le tour. |
| `INVALID_DUEL_ID` | Extension A (Duel) | Code personnalisé de duel ne respectant pas 3 à 12 lettres ASCII A–Z. |
| `DUEL_EXISTS` | Extension A (Duel) | Tentative de `CREATE_DUEL` avec un code déjà actif dans `self.duels`. |
| `INTERNAL_ERROR` | Robustesse | Exception Python inattendue dans un handler : loggée côté serveur sans fuite de trace interne vers le client, la connexion reste ouverte. |

---

## 6. Serveur concurrent

### 6.1 Modèle retenu : boucle d'événements asynchrone (`asyncio`)

Le serveur ([server/server.py](server/server.py)) repose sur **`asyncio.start_server`**. Par rapport à un modèle multi-thread (un thread par client) ou multi-processus :
- il supporte de nombreux clients simultanés avec une empreinte mémoire minimale ;
- l'exécution coopérative sur un seul thread élimine les conditions de course (*race conditions*) sur les dictionnaires partagés `SessionManager.sessions`, `Server.duels` et `Server.finished_duels` sans recourir à des verrous (`threading.Lock`) complexes ;
- les rares opérations synchrones bloquantes (appel HTTP `urllib.request.urlopen` vers `trouve-mot.fr` dans `_handle_new_game`, `_handle_create_duel` et `_handle_rematch_duel`) sont déportées dans le pool de threads via `await asyncio.to_thread(get_word_from_api, category_id)` afin de ne jamais figer les autres joueurs.

### 6.2 Distinction socket d'écoute vs sockets clients

Le code sépare explicitement les deux rôles :
1. **Sockets d'écoute :** `server = await asyncio.start_server(self.recv, self.host, self.port, ssl=ssl_context)` ouvre les sockets en mode `listen()` sur toutes les interfaces configurées (`["0.0.0.0", "::"]`, port TCP `8888`).
2. **Sockets clients dédiées :** pour chaque connexion entrante acceptée (`accept()`), `asyncio` crée une paire `(reader: StreamReader, writer: StreamWriter)` propre au client et lance une coroutine `self.recv(reader, writer)` indépendante, dotée de son propre `StreamFramer` et de son propre pointeur `current_session`.

### 6.3 Tâches concurrentes annexes

En parallèle des coroutines clients, le serveur exécute :
- `_cleanup_loop()` (tâche `asyncio` réveillée chaque seconde) : purge les sessions expirées (`clean_expired_sessions`), applique les timeouts de 30 s en solo et en duel (`check_turn_timeouts`) et déclare les forfaits de duel après 60 s (`check_duel_forfeits`) ;
- `_forfeit_after_disconnect()` (tâche `asyncio` armée lors d'une coupure en duel) : attend `FORFAIT_DELAY` (60 s) puis déclenche le forfait si le joueur n'a pas envoyé `RESUME` ;
- `DiscoveryServer` (thread daemon dédié dans [protocol/discovery.py](protocol/discovery.py)) : écoute les datagrammes UDP `DISCOVER` via `select.select()` sans interférer avec la boucle TCP.

---

## 7. Déconnexion, reprise de session et idempotence

### 7.1 Mécanisme de reprise de session (`RESUME`)

1. **Comment est créé le `session_id` ?**
   À la réception de `HELLO`, `GameSession.__init__` génère deux identifiants aléatoires cryptographiquement indépendants via `str(uuid.uuid4())` : `session_id` (identifiant de session) et `auth_token` (jeton secret d'authentification). Tous deux sont transmis dans `WELCOME`, sauvegardés côté serveur dans `server_sessions.json` et stockés côté client dans `session.json` sous la clé du pseudo (avec `last_seen` et `next_request_id`).

2. **Combien de temps une session déconnectée reste-t-elle valide ?**
   Le délai de validité (TTL) est fixé à **60 secondes** (`SessionManager(timeout=60)` côté serveur, `SESSION_TTL = 60` côté client). Dès la coupure de la socket (sans `QUIT`), `handle_disconnect()` passe `is_connected = False` et horodate `disconnect_timestamp = time.time()`. Au-delà de 60 s, `is_expired(60)` devient vrai : la session est supprimée par `_cleanup_loop()` (ou immédiatement lors d'un `get_session()`). En duel, la même grâce de 60 s (`FORFAIT_DELAY = 60`) s'applique avant de déclarer le forfait.

3. **Comment le client prouve-t-il qu'il reprend sa propre session ?**
   Le client ouvre une nouvelle connexion TCP/TLS et envoie `RESUME` avec son `session_id` (en-tête) et son `auth_token` (dans `payload`). Le serveur vérifie la correspondance via `secrets.compare_digest(auth_token, self.auth_token)` (comparaison en temps constant prévenant les attaques par canal auxiliaire temporel). Si le jeton est erroné, la reprise est rejetée par `ERROR (PLAYER_NOT_ALLOWED)`. Si le jeton est valide, le serveur réattache la nouvelle socket (`current_session.owner = writer`), réinitialise le minuteur de coup et renvoie immédiatement `DUEL` (si duel en cours), `STATE` (si partie solo) ou `STATE (status: "IDLE")`.

4. **Que se passe-t-il lorsque la session demandée n'existe plus ?**
   Si le `session_id` est inconnu, déjà clôturé par `QUIT` ou expiré (> 60 s), `SessionManager.get_session()` supprime l'entrée expirée et renvoie `None`. Le serveur retourne `ERROR` avec `code = "UNKNOWN_SESSION"`. Dans l'IHM, `HangmanApp._login()` détecte l'échec de `RESUME`, ferme proprement la tentative et enchaîne automatiquement sur `HELLO` pour ouvrir une nouvelle session.

**Gestion de la concurrence de sockets lors d'une reconnexion rapide :** si une nouvelle socket reprend la session *avant* que le bloc `finally` de l'ancienne socket morte ne s'exécute, la garde `if current_session.owner is writer:` dans `Server.recv` empêche l'ancienne coroutine de suspendre par erreur la nouvelle connexion active.

### 7.2 Ambiguïté après coupure et idempotence (`request_id`)

**Problématique :** si le client envoie `LETTER ("E")` (`request_id = 42`), que le serveur traite la lettre, mais que la connexion TCP coupe avant que la réponse `STATE` n'atteigne le client, ce dernier ne sait pas si son coup a été pris en compte ou perdu. Sans précaution, retransmettre `LETTER ("E")` provoquerait soit une erreur `INVALID_LETTER` (« déjà essayée »), soit un double effet indésirable.

**Mécanisme implémenté :**
1. **Numérotation monotone persistante côté client :** `GameClient` attribue à chaque nouvelle requête un `request_id` croissant (`1, 2, 3, ...`) et sauvegarde `next_request_id` dans `session.json` afin d'éviter toute collision de numéros après redémarrage et `RESUME`.
2. **Cache d'idempotence sécurisé côté serveur ([core/session.py](core/session.py), [server/server.py](server/server.py)) :**
   - Après traitement d'une commande authentifiée (hors `QUIT`), le serveur appelle `current_session.save_response(msg.request_id, response, request_type=msg.type, request_payload=msg.payload)`.
   - À l'arrivée de toute requête authentifiée, `_dispatch_message` interroge `current_session.get_cached_response(msg.request_id, request_type=msg.type, request_payload=msg.payload)`.
   - Si le triplet `(request_id, type, payload)` correspond à la dernière requête traitée, le serveur **ne réexécute pas `Pendu.guess()`** et renvoie directement la réponse sérialisée mise en cache (validé par `test_idempotence_replay_request`).
   - La comparaison du `request_type` et du `request_payload` évite tout faux cache hit si un client externe venait à réutiliser un même `request_id` pour une commande différente (validé par `test_idempotence_does_not_collide_on_different_command_same_request_id`).

---

## 8. Extensions implémentées

Le projet intègre **6 extensions protocolaires** (A, B, C, D, F, G) ainsi que **4 améliorations complémentaires** (découverte UDP Multicast/Broadcast, dictionnaire API 27 catégories, IHM CustomTkinter avec inspecteur de trames, conteneurisation Docker & CI/CD).

### 8.1 Extension A — Jeu Joueur contre Joueur : Duel 1v1 (`server/duel.py`)

- **Création et jonction :** un joueur crée un duel via `CREATE_DUEL` avec un code choisi (3 à 12 lettres ASCII A–Z) ou généré automatiquement (`EN_ATTENTE`). Le second joueur saisit ce code via `JOIN_DUEL`, ce qui passe le duel à `EN_COURS` et pousse `DUEL_STATE` (`request_id: 0`) au créateur. Un troisième joueur est refusé (`INVALID_STATE`).
- **Règles tour par tour :** les deux joueurs partagent un même mot secret et un compteur commun de 6 erreurs. Le créateur commence (`turn_index = 0`) ; le tour alterne après chaque lettre valide. Jouer hors tour renvoie `ERROR (NOT_YOUR_TURN)`.
- **Fin de partie et revanche :** celui qui découvre la dernière lettre gagne (`reason: "victoire"`), 6 erreurs entraînent une défaite commune (`reason: "défaite"`), un `QUIT` ou une absence > 60 s entraîne une victoire par `"forfait"`. À la fin (`TERMINE`), le duel est conservé dans `Server.finished_duels` : les deux joueurs peuvent voter via `REMATCH_DUEL` (`rematch_votes`), ce qui relance automatiquement une nouvelle manche dès les deux votes réunis.
- **Déconnexion et reprise en duel :** une coupure TCP laisse 60 s (`FORFAIT_DELAY`) pour revenir via `RESUME`, qui restaure directement le duel (`DUEL`).

### 8.2 Extension B — Salons (`JOIN_ROOM`, `LEAVE_ROOM`)

- Implémentée côté protocole et serveur (`_handle_join_room`, `_handle_leave_room`, réponse `ROOM`, `session.room_id` persisté et filtrage du chat en `scope="room"`).
- **Choix de périmètre transparent :** les commandes `CREATE_ROOM` et `LIST_ROOMS` n'ont pas été ajoutées ; côté interface graphique, l'expérience multijoueur a été volontairement concentrée sur les **duels 1v1 par code** (Extension A) et le **chat global** afin de garder l'IHM épurée et intuitive.

### 8.3 Extension C — Chat et notifications temps réel multiplexés

- **Portée :** le protocole et le serveur supportent à la fois le **chat global** (`scope: "global"`, diffusé à tous les joueurs connectés et exposé dans l'onglet *Chat* de l'IHM) et le **chat par salon** (`scope: "room"`, diffusé uniquement aux joueurs partageant le même `room_id`).
- **Multiplexage sur une unique socket TCP :** pour empêcher qu'un message poussé par le serveur (`CHAT`, `DUEL_STATE`, `DUEL_END`, ou `STATE` sur timeout) ne soit confondu avec la réponse synchrone d'un `LETTER`, le protocole réserve **`request_id = 0`** exclusivement aux pushs serveur, tandis que les requêtes client commencent à `1`. Côté client, `_read_message()` (pendant une requête) et `poll()` (appelé toutes les 200 ms par l'IHM via `select.select(..., 0)` + `ssl.SSLSocket.pending()`) détectent `request_id == 0` dans `_store_if_push()` et placent ces événements dans `self.inbox`.

### 8.4 Extension D — Chronomètre autoritaire côté serveur (`30 s` par tour)

- Le délai maximal par tour est fixé côté serveur (`move_timeout = 30.0 s` par défaut, configurable via `--timeout` ou dans `NEW_GAME`).
- **En solo :** double contrôle. La boucle serveur `check_turn_timeouts()` (chaque seconde) détecte `session.is_timed_out()`, applique `+1` erreur, réinitialise le minuteur (ou passe à `PERDU` à 6 erreurs) et pousse un `STATE` (`request_id = 0`, `turn_timed_out = True`) au client. En complément, `_handle_letter()` vérifie aussi `is_timed_out()` avant d'évaluer une lettre et retourne `ERROR (TIMEOUT)` enrichi de l'état actualisé.
- **En duel :** `Duel.handle_turn_timeout()` ajoute `+1` erreur et passe automatiquement le tour à l'adversaire (ou termine le duel en défaite si `max_errors` est atteint), en poussant `DUEL_STATE` ou `DUEL_END` aux deux joueurs.
- Côté IHM, le compte à rebours affiché (`Temps : 00:30`) est purement indicatif et resynchronisé sur le champ `time_left` envoyé par le serveur.

### 8.5 Extension F — Compatibilité Dual-Stack IPv4 / IPv6

- Par défaut (`host=None`), `Server` écoute simultanément sur **`0.0.0.0` (IPv4)** et **`::` (IPv6)** sur le port `8888`.
- `connect_to_server()` dans [client/connection.py](client/connection.py) parcourt la liste des `endpoints` IPv4/IPv6 annoncés par le serveur avec repli automatique sur `127.0.0.1`.
- Le fonctionnement réel sur `127.0.0.1` et `::1` est validé par `test_ipv6_connection` et `test_full_game_lifecycle_real_sockets` ([test/test_integration.py](test/test_integration.py)).
- Le fichier [docker-compose.yml](docker-compose.yml) déploie un réseau bridge Docker **dual-stack** (`172.28.0.0/16` et `fd00:dead:beef::/64`).

### 8.6 Extension G — Sécurité TLS

#### Implémentation technique
- **Serveur (`create_server_ssl_context` dans [server/server.py](server/server.py)) :** charge `certs/server.crt` (certificat X.509) et `certs/server.key` (configurables via `SSL_CERT_FILE` et `SSL_KEY_FILE`) dans un contexte `ssl.Purpose.CLIENT_AUTH` transmis à `asyncio.start_server(..., ssl=ssl_context)`. TLS est activé par défaut en ligne de commande (`--tls`, désactivable avec `--no-tls`).
- **Client (`create_client_ssl_context` dans [client/connection.py](client/connection.py)) :** charge `certs/server.crt` (y compris embarqué dans `Pendu.exe` via `sys._MEIPASS`) avec **`verify_mode = ssl.CERT_REQUIRED`** (*certificate pinning* : tout serveur ne présentant pas la clé privée associée est rejeté) et `check_hostname = False` afin d'accepter les adresses IP dynamiques sur un réseau local.
- **Sécurité des secrets & Docker :** la clé privée `certs/server.key` est exclue de Git (`.gitignore`) et de l'image Docker (`.dockerignore`). Dans Docker Compose, elle est montée en lecture seule (`./certs:/app/certs:ro`) ; si elle est absente, [docker-entrypoint.sh](docker-entrypoint.sh) bascule automatiquement le serveur en `--no-tls`, et le client respecte le drapeau `use_tls` reçu dans l'offre UDP.

#### Ce que TLS apporte
1. **Confidentialité :** chiffrement intégral du flux TCP — un observateur réseau (Wireshark sur le LAN) ne peut lire ni les lettres jouées, ni les messages de chat, ni le jeton secret `auth_token`.
2. **Intégrité du canal :** authentification cryptographique (AEAD / MAC) des enregistrements TLS — toute altération de trame en transit interrompt la session TLS.
3. **Authentification du serveur :** grâce à `CERT_REQUIRED` et au certificat épinglé, le client vérifie cryptographiquement l'identité du serveur et se prémunit contre les attaques *Man-in-the-Middle* (MitM).

#### Ce que TLS ne remplace pas dans le protocole applicatif
1. **Le framing TCP :** TLS chiffre un flux d'octets continu sans notion de messages applicatifs ; `StreamFramer` et la limite `MAX_MESSAGE_SIZE` restent indispensables.
2. **La validation syntaxique et sémantique :** un client connecté en TLS peut tout à fait envoyer un JSON malformé, une lettre invalide ou tenter de tricher ; `Message.deserialize()` et l'arbitrage autoritaire de `Pendu`/`Duel` restent obligatoires.
3. **L'authentification et l'autorisation de session applicative :** TLS authentifie le serveur (et non l'utilisateur dans ce mode unidirectionnel) ; le `auth_token` vérifié par `secrets.compare_digest` reste indispensable pour empêcher un client d'usurper la session d'un autre joueur via `RESUME`.
4. **La machine à états, la reprise et l'idempotence :** TLS est lié à la durée de vie de la socket TCP ; dès que la connexion coupe, seule la couche Session applicative (`RESUME`, `request_id`, TTL 60 s) permet de restaurer la partie sans doublon.

> **Mise en perspective production :** dans un déploiement professionnel sur Internet, on remplace le certificat auto-signé épinglé par un certificat signé par une autorité de certification publique (ex. Let's Encrypt) lié à un nom de domaine DNS avec `check_hostname = True`, et la clé privée est injectée par un gestionnaire de secrets (Vault, Kubernetes Secrets).

### 8.7 Extensions supplémentaires réalisées

1. **Découverte automatique LAN via UDP Multicast / Broadcast ([protocol/discovery.py](protocol/discovery.py)) :**
   - Le serveur démarre `DiscoveryServer` sur le port UDP `8889` en rejoignant le groupe **Multicast IPv4 `239.255.42.99`** (RFC 2365) et le groupe **Multicast IPv6 Link-Local `ff02::42`** (RFC 4291), en plus du Broadcast IPv4.
   - Lorsque l'utilisateur clique sur **« Connexion »**, l'IHM sonde automatiquement le réseau (`{"type": "DISCOVER"}`) dans un thread secondaire : chaque serveur répond en **UDP Unicast** par une offre `OFFER` contenant `server_id`, `server_name`, `tcp_port`, `players_count`, `use_tls` et `endpoints`.
   - S'il y a 1 serveur, la connexion est immédiate ; s'il y en a plusieurs, une liste déroulante s'affiche ; si aucun n'est trouvé, repli automatique sur `127.0.0.1:8888`.
2. **Dictionnaire dynamique 27 catégories avec secours hors-ligne ([core/words.py](core/words.py)) :**
   - Interrogation non bloquante (`asyncio.to_thread`) de l'API `trouve-mot.fr` avec 27 thèmes sélectionnables dans l'IHM, décomposition des ligatures (`œ` → `OE`, `æ` → `AE`), suppression des diacritiques Unicode (`NFD`) et repli transparent sur `MOTS_SECOURS` hors connexion.
3. **Interface graphique CustomTkinter avec Inspecteur Réseau ([client/gui.py](client/gui.py)) :**
   - Séparation Vue / Contrôleur (`HangmanApp` / `GameController`), thème sombre, potence ASCII en 7 étapes, clavier virtuel A–Z + saisie clavier physique, bouton « Nouvelle manche » automatiquement grisé pendant une manche en cours, contrôles Duel 1v1 + bouton « Rejouer », onglet *Chat* global et onglet *Réseau* affichant en direct chaque trame brute envoyée/reçue avec sa taille en octets.
4. **Conteneurisation Docker & Pipeline CI/CD (`.github/workflows/`) :**
   - `ci.yml` : exécution automatique des 164 tests sous Ubuntu avec serveur X virtuel (`xvfb-run`) et certificat TLS éphémère.
   - `docker-publish.yml` : build et publication multi-architecture (`linux/amd64`, `linux/arm64`) sur GitHub Container Registry (`ghcr.io`).
   - `release-client.yml` : compilation PyInstaller du client Windows autonome `Pendu.exe` (embarquant `certs/server.crt`) publié dans les GitHub Releases.

---

## 9. Qualité logicielle, choix techniques et axes d'amélioration

### 9.1 Validation par tests automatisés (`pytest`)

L'exécution complète de la suite (`pytest -q`) valide **164 tests passés (0 échec)** répartis sur 9 modules :

| Fichier de tests | Nb tests | Couverture |
| :--- | :---: | :--- |
| [test/test_pendu.py](test/test_pendu.py) | 13 | Règles métier du Pendu, victoire, défaite, abandon, normalisation et exceptions |
| [test/test_session.py](test/test_session.py) | 11 | Cycle de vie `GameSession`, TTL 60 s, `auth_token`, cache d'idempotence, `SessionManager` |
| [test/test_message.py](test/test_message.py) | 21 | Sérialisation/désérialisation JSON UTF-8, validation stricte de tous les types et champs |
| [test/test_framing.py](test/test_framing.py) | 8 | Messages fragmentés, concaténés dans un même chunk, trame > 8192 octets |
| [test/test_discovery.py](test/test_discovery.py) | 4 | Sondage UDP `DISCOVER` / `OFFER`, déduplication `server_id` et métadonnées |
| [test/test_server.py](test/test_server.py) | 56 | Dispatch complet, FSM, erreurs, chat, salons, duels 1v1, forfaits, timeouts 30 s, revanche, persistance, idempotence |
| [test/test_client.py](test/test_client.py) | 28 | `GameClient`, framing, `poll()` non bloquant, `session.json`, multi-endpoints, requêtes duel/chat |
| [test/test_gui.py](test/test_gui.py) | 18 | Interactions `HangmanApp` (découverte auto, solo, duel, revanche, timeout, chat, boutons) |
| [test/test_integration.py](test/test_integration.py) | 5 | Sockets réelles : cycle complet, coupure + `RESUME`, idempotence, **IPv6 (`::1`)**, **TLS bout-en-bout** |
| **Total** | **164** | **100 % de réussite** |

### 9.2 Principaux choix techniques

- **`asyncio` mono-thread + `asyncio.to_thread` :** concurrence haute sans verrous sur l'état partagé (`sessions`, `duels`) tout en isolant l'appel HTTP bloquant vers `trouve-mot.fr`.
- **Protocole JSON délimité par `\n` :** inspection directe dans Wireshark et dans l'onglet *Réseau* de l'IHM, avec plafond strict à `8192` octets contre le déni de service mémoire.
- **Convention `request_id == 0` pour les pushs :** permet de multiplexer les notifications asynchrones (`CHAT`, `DUEL_STATE`, `DUEL_END`, `STATE`) et les requêtes synchrones sur une seule connexion TCP sans ouvrir un second port.
- **Découverte UDP zéro-configuration :** le joueur saisit uniquement son pseudo et clique sur « Connexion » sur le réseau local.
- **Cache d'idempotence à un niveau (`last_response`) :** mémorise la dernière requête validée, ce qui couvre simplement le cas d'ambiguïté de la dernière commande avant coupure.
- **Épinglage TLS avec `check_hostname = False` :** choix assumé pour tolérer les adresses IP dynamiques d'un réseau local tout en imposant `CERT_REQUIRED` sur le certificat public embarqué.

### 9.3 Axes d'amélioration et évolutions possibles

#### 1. Passage hors-LAN : *Master Server* et orchestration Kubernetes
- **Limite actuelle :** la découverte UDP (`239.255.42.99`, `ff02::42`, Broadcast) et le balayage unicast `/24` de secours dans `discover_servers()` sont strictement limités au réseau local (bloqués par les routeurs hors LAN).
- **Architecture cible sur Internet :**
  - **Annuaire centralisé (*Master Server*) :** un service dédié exposé derrière un **nom de domaine DNS** (enregistrements `A`/`AAAA` et éventuellement `SRV`). Les serveurs de jeu s'y enregistrent et envoient des *heartbeats* périodiques (endpoint public, `players_count`, `use_tls`). Au lieu d'un `DISCOVER` UDP, le client interroge le Master Server en HTTPS/TLS pour lister les serveurs actifs.
  - **Déploiement sur Kubernetes :** le Master Server et les pods de serveurs de jeu sont déployés via des `Deployment` managés ; **CoreDNS** assure la résolution interne entre pods (ex. accès à un cache partagé **Redis** pour externaliser les sessions en cas de montée en charge horizontale via `HorizontalPodAutoscaler`), tandis qu'un **Service `LoadBalancer`** (ou *Ingress* / Gateway TCP) expose une IP publique stable vers Internet.
  - **Traversée NAT (auto-hébergement) :** si un serveur de jeu est lancé chez un particulier derrière une box sans redirection de port, l'ajout de **STUN/ICE** ou d'un **relais (TURN)** permet d'établir la connexion sans configuration manuelle du routeur.

#### 2. Détection des coupures silencieuses et IHM non bloquante
- **Heartbeat applicatif (`PING` / `PONG`) :** sur Internet ou derrière un pare-feu/NAT agressif, une socket TCP inactive peut être coupée silencieusement sans paquet `FIN` ni `RST` (*half-open connection*). L'envoi périodique d'un `PING`/`PONG` permettrait au client et au serveur de détecter la perte réseau en quelques secondes au lieu d'attendre une future écriture.
- **Client réseau asynchrone côté IHM :** si la découverte UDP s'exécute déjà dans un thread secondaire, les requêtes TCP unitaires (`_do()`) restent synchrones sur le thread Tkinter (jusqu'à `5 s` en cas de perte totale de routage). Les déporter dans un thread réseau dédié avec file `queue.Queue` supprimerait tout micro-gel visuel.

#### 3. Durcissement sécurité et protection anti-abus
- **Rotation du jeton `auth_token` à chaque `RESUME` :** renouveler le jeton secret après chaque reprise réussie limiterait l'impact d'un jeton intercepté ou lu localement (protection anti-rejeu renforcée).
- **Certificats CA / SAN et mTLS :** remplacer l'épinglage auto-signé par un certificat signé par une autorité publique (ex. Let's Encrypt) avec `check_hostname = True` (ou des entrées *Subject Alternative Name* IP en LAN), voire activer le TLS mutuel (mTLS) pour authentifier des clients de confiance.
- **Limitation de débit (*rate-limiting*) et *backpressure* :** limiter le nombre de messages `CHAT`, `LETTER` ou `CREATE_DUEL` par seconde et par session/IP, et surveiller la taille du tampon d'écriture (`transport.get_write_buffer_size()`) lors des diffusions pour éviter qu'un client lent ne sature le serveur.

#### 4. Évolutions protocolaires, observabilité et fonctionnalités
- **Cache d'idempotence multi-requêtes :** étendre `last_response` à un buffer circulaire borné (ex. les 10 derniers `request_id`) afin de tolérer la perte simultanée de plusieurs acquittements lors d'un envoi en rafale.
- **Observabilité (métriques et logs structurés) :** exposer un endpoint `/metrics` au format **Prometheus** (sessions actives/suspendues, latence de traitement, taux de `RESUME` réussis, timeouts de tour) pour superviser plusieurs instances conteneurisées.
- **Fonctionnalités utilisateur :** exposer les salons déjà présents dans le protocole (`CREATE_ROOM`, `LIST_ROOMS` et chat par salle dans l'IHM), ajouter un mode spectateur sur les duels en cours et persister un classement/historique des joueurs dans une base de données (SQLite ou PostgreSQL).

---

## 10. Guide d'exécution et scénario de démonstration

### 10.1 Commandes de lancement

#### Depuis les sources Python

```powershell
# 1. Installation des dépendances
python -m pip install -r requirements.txt

# 2. Génération d'une paire TLS locale si certs/server.key est absent
openssl req -x509 -newkey rsa:2048 -nodes -keyout certs/server.key -out certs/server.crt -days 365 -subj "/CN=localhost"

# 3. Démarrage du serveur (Dual-Stack IPv4/IPv6, TCP 8888, TLS actif, UDP 8889, timeout 30 s)
python -m server.server
# Ou sans TLS en local :
python -m server.server --no-tls

# 4. Démarrage d'un ou plusieurs clients graphiques
python -m client.gui
# Ou via le point d'entrée :
python run_client.py

# 5. Exécution de la suite complète de tests
pytest -v
```

#### Serveur conteneurisé (Docker / GHCR)

```powershell
# Option 1 — Via Docker Compose (build local + réseau bridge Dual-Stack IPv4/IPv6 + certs montés)
docker compose up --build

# Option 2 — Via l'image multi-arch publiée sur GHCR avec TLS activé
docker run -d --name pendu_server -p 8888:8888 -p 8889:8889/udp -v "${PWD}/certs:/app/certs:ro" ghcr.io/mattmathbg/pendu_reseaux:latest

# Option 3 — Via l'image GHCR sans clé privée montée (bascule automatique en --no-tls)
docker run -d --name pendu_server -p 8888:8888 -p 8889:8889/udp ghcr.io/mattmathbg/pendu_reseaux:latest
```

#### Client Windows autonome (`Pendu.exe`)

- **Utilisation directe :** télécharger `Pendu.exe` (ou `Pendu-Windows-x64.zip`) depuis les *GitHub Releases* du dépôt et le lancer (aucune installation Python requise ; le certificat public `certs/server.crt` est embarqué dans l'exécutable).
- **Compilation locale (PyInstaller) :**

```powershell
pip install pyinstaller customtkinter
pyinstaller --noconfirm --onefile --windowed --name "Pendu" --paths "." --collect-all customtkinter --add-data "certs/server.crt;certs" run_client.py
.\dist\Pendu.exe
```

### 10.2 Scénario de démonstration

| # | Étape | Manipulation lors de la démonstration | Vérification observable |
| :-: | :--- | :--- | :--- |
| **1** | **Démarrage du serveur** | Lancer `python -m server.server` (ou `docker compose up --build`). | Le terminal affiche l'écoute dual-stack `('0.0.0.0', 8888)` et `('::', 8888, 0, 0)` ainsi que le répondeur UDP `8889`. |
| **2** | **Connexion d'un client** | Lancer `python -m client.gui` (ou `Pendu.exe`), saisir « Alice » et cliquer sur **Connexion**. | Découverte UDP automatique, handshake TLS (`TLS 🔒`), échange `HELLO` → `WELCOME` visible dans l'onglet **Réseau**. |
| **3** | **Création d'une partie** | Sélectionner une catégorie (ex. *Animaux*) et cliquer sur **Nouvelle manche**. | Échange `NEW_GAME` → `STATE` (`EN_COURS`), mot masqué affiché, minuteur `00:30` actif, bouton **Nouvelle manche** grisé. |
| **4** | **Plusieurs échanges client ↔ serveur** | Cliquer sur plusieurs lettres (ou taper au clavier physique). | Chaque lettre déclenche `LETTER` → `STATE`, colore les touches (vert/rouge), met à jour la potence et réinitialise le chrono. |
| **5** | **Partie gagnée ou perdue** | Terminer la manche (victoire, 6 erreurs ou expiration du chrono). | Statut `GAGNE` ou `PERDU`, révélation du `secret_word` par le serveur, bouton **Nouvelle manche** réactivé. |
| **6** | **Traitement d'un message invalide** | Montrer les tests dédiés (`pytest -k "malformed or oversized or invalid_letter or not_your_turn"`) ou envoyer un code duel invalide dans l'IHM. | Le serveur répond `ERROR` (`INVALID_MESSAGE`, `INVALID_LETTER`, `INVALID_DUEL_ID`, `NOT_YOUR_TURN`) sans planter ni couper la session (sauf trame > 8192 o). |
| **7** | **Plusieurs clients simultanés** | Ouvrir un second `python -m client.gui` (« Bob ») : jouer simultanément en solo, échanger dans l'onglet **Chat**, puis lancer un **Duel 1v1** (`CREATE_DUEL` / `JOIN_DUEL` + **Rejouer**). | Sessions indépendantes, push temps réel (`request_id: 0`) pour `CHAT`, `DUEL_STATE` et `DUEL_END`, alternance stricte des tours. |
| **8** | **Déconnexion d'un client** | Fermer la fenêtre d'Alice (ou cliquer sur **Déconnecter**) en pleine partie solo ou en plein duel. | Le serveur journalise la suspension de la session pour 60 s (`handle_disconnect`), sans déconnecter Bob. |
| **9** | **Reconnexion et reprise de session** | Relancer le client avec le pseudo « Alice » sous 60 s et cliquer sur **Connexion**. | `_login()` lit `session.json`, envoie `RESUME` avec `session_id` + `auth_token` → le serveur renvoie `STATE` (ou `DUEL`) avec toute la progression intacte. |
