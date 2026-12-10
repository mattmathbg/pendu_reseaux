
import json
import os
import time
import uuid
import secrets
from core.pendu import GameState, Pendu
from protocol.message import Message


class GameSession:
     session_id: str
     auth_token: str
     player_name: str
     room_id: str | None
     game: Pendu | None
     is_connected: bool
     disconnect_timestamp: float | None # l'heure a laquelle le joueur a couper sa connexion
     move_timeout: float #la durée max pour jouer un tour 
     last_move_timestamp: float | None #l'heure du début du tour actuel 
     
     def __init__(self, player_name: str, move_timeout: float = 30.0) -> None:
          """Crée une session joueur avec son identifiant, son jeton et son état de jeu."""
          self.session_id = str(uuid.uuid4())
          self.auth_token = str(uuid.uuid4())
          self.player_name = player_name
          self.game = None
          self.theme = "DIVERS"
          self.is_connected = True
          self.disconnect_timestamp = None
          self.owner = None
          self.last_response = None
          self.room_id = None
          self.move_timeout = move_timeout
          self.last_move_timestamp = None
          self.duel = None

     def to_dict(self) -> dict:
          """Sérialise la session et la partie solo ou duo pour la mettre en json et la stocker sur le disque"""
          now = time.time()
          data = {
               "session_id": self.session_id,
               "auth_token": self.auth_token,
               "player_name": self.player_name,
               "room_id": self.room_id,
               "last_seen": now if self.is_connected else (self.disconnect_timestamp or now),
               "move_timeout": self.move_timeout,
               "last_move_timestamp": self.last_move_timestamp,
               "theme": self.theme,
               "game": None,
          }
          if self.game is not None:
               data["game"] = {
                    "secret_word": self.game.secret_word,
                    "guessed_letters": sorted(self.game.guessed_letters),
                    "max_errors": self.game.max_errors,
                    "current_errors": self.game.current_errors,
                    "state": self.game.state.value,
               }
          return data

     @classmethod
     def from_dict(cls, data: dict) -> "GameSession":
          """Reconstruit une session déconnectée depuis un dictionnaire sauvegardé."""
          session = cls(
               player_name=data["player_name"],
               move_timeout=float(data.get("move_timeout", 30.0)),
          )
          session.session_id = data["session_id"]
          session.auth_token = data["auth_token"]
          session.room_id = data.get("room_id")
          session.is_connected = False
          session.disconnect_timestamp = float(data.get("last_seen", time.time()))
          session.last_move_timestamp = data.get("last_move_timestamp")
          session.theme = data.get("theme", "DIVERS")
          game_data = data.get("game")
          if isinstance(game_data, dict) and isinstance(game_data.get("secret_word"), str):
               game = Pendu(
                    secret_word=game_data["secret_word"],
                    max_errors=int(game_data.get("max_errors", 6)),
               )
               game.guessed_letters = set(game_data.get("guessed_letters", []))
               game.current_errors = int(game_data.get("current_errors", 0))
               try:
                    game.state = GameState(game_data.get("state", GameState.IN_PROGRESS.value))
               except ValueError:
                    game.state = GameState.IN_PROGRESS
               session.game = game
          return session
     
     def handle_disconnect(self) -> None:
          """
          Gère la déconnexion d'un joueur en mettant à jour l'état de la session.
          """
          self.is_connected = False
          self.disconnect_timestamp = time.time()
     
     def reconnect(self, auth_token: str) -> bool:
          """Restaure la connexion si le jeton d'authentification est valide."""
          if not secrets.compare_digest(auth_token, self.auth_token):
               return False
          self.is_connected = True
          self.disconnect_timestamp = None
          return True

     def save_response(
          self,
          request_id: int,
          response: dict | Message,
          request_type: str | None = None,
          request_payload: dict | None = None,
     ) -> None:
          """Mémorise une réponse pour rejouer une requête déjà traitée."""
          self.last_response = {
               "request_id": request_id,
               "request_type": request_type,
               "request_payload": request_payload,
               "response": response.serialize() if isinstance(response, Message) else response,
          }
          
     def get_cached_response(
          self,
          request_id: int,
          request_type: str | None = None,
          request_payload: dict | None = None,
     ) -> dict | bytes | None:
          """Retourne la dernière réponse mise en cache si l'identifiant (et la requête) correspondent."""
          if self.last_response is None or self.last_response["request_id"] != request_id:
               return None
          cached_type = self.last_response.get("request_type")
          if request_type is not None and cached_type is not None and cached_type != request_type:
               return None
          cached_payload = self.last_response.get("request_payload")
          if request_payload is not None and cached_payload is not None and cached_payload != request_payload:
               return None
          return self.last_response["response"]
     
     def is_expired(self, timeout: float = 60) -> bool:
          """
          Vérifie si la session a expiré après un certain délai d'inactivité.
          """
          if self.is_connected:
               return False
          if self.disconnect_timestamp is None:
               return True
          return (time.time() - self.disconnect_timestamp) > timeout

     def reset_move_timer(self) -> None:
          """Réinitialise le chronomètre pour le coup suivant."""
          self.last_move_timestamp = time.time()

     def is_timed_out(self) -> bool:
          """Vérifie si le temps maximal alloué pour jouer a expiré."""
          if self.last_move_timestamp is None:
               return False
          if self.game is None or self.game.is_finished():
               return False
          return (time.time() - self.last_move_timestamp) > self.move_timeout

     def time_left(self) -> float:
          """Renvoie le nombre de secondes restantes pour jouer le coup."""
          if self.last_move_timestamp is None:
               return self.move_timeout
          elapsed = time.time() - self.last_move_timestamp
          return max(0.0, self.move_timeout - elapsed)

class SessionManager:
     """Conserve les sessions actives ou temporairement suspendues du serveur."""

     sessions: dict[str, GameSession]
     timeout: float     
     def __init__(self, timeout: float = 60, storage_path: str | None = None) -> None:
          """Initialise le registre des sessions avec son délai d'expiration."""
          self.sessions = {}
          self.timeout = timeout
          self.storage_path = storage_path
          if self.storage_path:
               self.load_sessions()

     def save_sessions(self) -> None:
          """Persiste les sessions actives/suspendues sur disque si un chemin est configuré."""
          if not self.storage_path:
               return
          expired = [sid for sid, s in self.sessions.items() if s.is_expired(self.timeout)]
          for sid in expired:
               del self.sessions[sid]
          if not self.sessions:
               if os.path.exists(self.storage_path):
                    try:
                         os.remove(self.storage_path)
                    except OSError:
                         pass
               return
          payload = {sid: s.to_dict() for sid, s in self.sessions.items()}
          try:
               with open(self.storage_path, "w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=2)
          except OSError:
               pass

     def load_sessions(self) -> None:
          """Recharge les sessions non expirées depuis le fichier JSON du serveur."""
          if not self.storage_path or not os.path.exists(self.storage_path):
               return
          try:
               with open(self.storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
          except Exception:
               return
          if not isinstance(data, dict):
               return
          for sid, entry in data.items():
               if not isinstance(sid, str) or not isinstance(entry, dict):
                    continue
               if not isinstance(entry.get("session_id"), str) or not isinstance(entry.get("auth_token"), str):
                    continue
               if not isinstance(entry.get("player_name"), str):
                    continue
               try:
                    session = GameSession.from_dict(entry)
               except Exception:
                    continue
               if not session.is_expired(self.timeout):
                    self.sessions[session.session_id] = session
          
     def create_session(self, player_name: str, move_timeout: float = 30.0) -> GameSession:
          """Crée une session joueur puis l'ajoute au registre."""
          session = GameSession(player_name, move_timeout=move_timeout)
          self.sessions[session.session_id] = session
          self.save_sessions()
          return session
     
     def get_session(self, session_id: str) -> GameSession | None:
          """Retourne une session valide ou la supprime si elle a expiré."""
          x = self.sessions.get(session_id)
          if x and x.is_expired(self.timeout):
               del self.sessions[session_id]
               self.save_sessions()
               return None
          return x
     
     def clean_expired_sessions(self) -> None:
          """Supprime toutes les sessions suspendues dont la reprise est expirée."""
          expired_sessions = [session_id for session_id, session in self.sessions.items() if session.is_expired(self.timeout)]
          for session_id in expired_sessions:
               del self.sessions[session_id]
          if expired_sessions:
               self.save_sessions()
     
     def remove_session(self, session_id: str) -> None:
          """Supprime une session du registre lorsqu'elle est fermée."""
          if session_id in self.sessions:
               del self.sessions[session_id]
               self.save_sessions()
          