
import time
import uuid
import secrets
from core.pendu import Pendu
from protocol.message import Message


class GameSession:
     session_id: str
     auth_token: str
     player_name: str
     room_id: str | None
     game: Pendu | None
     is_connected: bool
     disconnect_timestamp: float | None
     move_timeout: float
     last_move_timestamp: float | None
     
     def __init__(self, player_name: str, move_timeout: float = 60.0) -> None:
          """Crée une session joueur avec son identifiant, son jeton et son état de jeu."""
          self.session_id = str(uuid.uuid4())
          self.auth_token = str(uuid.uuid4())
          self.player_name = player_name
          self.game = None
          self.is_connected = True
          self.disconnect_timestamp = None
          self.owner = None
          self.last_response = None
          self.room_id = None
          self.move_timeout = move_timeout
          self.last_move_timestamp = None
          self.duel = None
     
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
     def __init__(self, timeout: float = 60) -> None:
          """Initialise le registre des sessions avec son délai d'expiration."""
          self.sessions = {}
          self.timeout = timeout
          
          
     def create_session(self, player_name: str, move_timeout: float = 60.0) -> GameSession:
          """Crée une session joueur puis l'ajoute au registre."""
          session = GameSession(player_name, move_timeout=move_timeout)
          self.sessions[session.session_id] = session
          return session
     
     def get_session(self, session_id: str) -> GameSession | None:
          """Retourne une session valide ou la supprime si elle a expiré."""
          x = self.sessions.get(session_id)
          if x and x.is_expired(self.timeout):
               del self.sessions[session_id]
               return None
          return x
     
     def clean_expired_sessions(self) -> None:
          """Supprime toutes les sessions suspendues dont la reprise est expirée."""
          expired_sessions = [session_id for session_id, session in self.sessions.items() if session.is_expired(self.timeout)]
          for session_id in expired_sessions:
               del self.sessions[session_id]
     
     def remove_session(self, session_id: str) -> None:
          """Supprime une session du registre lorsqu'elle est fermée."""
          if session_id in self.sessions:
               del self.sessions[session_id]
          