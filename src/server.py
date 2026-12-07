import argparse
import socket
import threading
import time

from deck import Deck
from hand import Hand
from fsm import GameStateMachine
from protocol import send_message, receive_message


class GameLobby:
    def __init__(self):
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.game_started = threading.Event()

        self.players = []
        self.fsm = GameStateMachine()
        self.deck = None
        self.dealer_hand = Hand()

        self.replay_votes = {1: None, 2: None}
        self.game_ended = False

    def register_player(self, name, address, connection):
        with self.lock:
            for player in self.players:
                if player["name"] == name:
                    if player["connected"]:
                        return None

                    if (
                        player["disconnected_at"] is None
                        or time.time() - player["disconnected_at"] > 60
                    ):
                        print(
                            f"[SERVER] Reconnect window expired for {name}"
                        )
                        return None

                    player["connection"] = connection
                    player["address"] = address
                    player["connected"] = True
                    player["disconnected_at"] = None

                    print(
                        f"[SERVER] {name} reconnected as "
                        f"Player {player['player_number']}"
                    )

                    return player["player_number"], True

            if len(self.players) >= 2:
                return None

            player_number = len(self.players) + 1

            player = {
                "name": name,
                "player_number": player_number,
                "address": address,
                "hand": Hand(),
                "connection": connection,
                "connected": True,
                "disconnected_at": None
            }

            self.players.append(player)

            print(
                f"[SERVER] Registered {name} as Player {player_number}"
            )

            if len(self.players) == 2:
                self.fsm.transition_to("STARTING_GAME")
                self.start_game()
                self.fsm.transition_to("PLAYER_1_TURN")
                self.game_started.set()

            return player_number, False

    def disconnect_player(self, player_number, connection):
        with self.lock:
            player = self.players[player_number - 1]

            if (
                player["connection"] is connection
                and player["connected"]
            ):
                player["connected"] = False
                player["disconnected_at"] = time.time()

                print(
                    f"[SERVER] {player['name']} disconnected. "
                    f"60-second reconnect window started."
                )

    def is_current_connection(self, player_number, connection):
        with self.lock:
            player = self.players[player_number - 1]

            return (
                player["connection"] is connection
                and player["connected"]
            )

    def start_game(self):
        """Create a fresh deck and deal a new round."""
        self.deck = Deck()
        self.deck.fisher_yates_shuffle()

        for _ in range(2):
            for player in self.players:
                player["hand"].add_card(self.deck.draw_card())

            self.dealer_hand.add_card(self.deck.draw_card())

        print("[SERVER] Initial hands dealt")

        for player in self.players:
            print(
                f"[SERVER] {player['name']}: "
                f"{player['hand'].cards} "
                f"(Score: {player['hand'].calculate_score()})"
            )

        print(
            f"[SERVER] Dealer showing: "
            f"{self.dealer_hand.cards[0]}"
        )

    def get_game_start_message(self, player_number):
        with self.lock:
            player = self.players[player_number - 1]

            return {
                "type": "GAME_START",
                "player_number": player_number,
                "players": [p["name"] for p in self.players],
                "state": self.fsm.state,
                "hand": player["hand"].cards,
                "score": player["hand"].calculate_score(),
                "dealer_upcard": self.dealer_hand.cards[0]
            }

    def process_action(self, player_number, action):
        """Validate and process a player's HIT or STAND action."""
        with self.lock:
            expected_player = {
                "PLAYER_1_TURN": 1,
                "PLAYER_2_TURN": 2
            }.get(self.fsm.state)

            if expected_player != player_number:
                return {
                    "type": "ERROR",
                    "message": "It is not your turn."
                }

            if action == "HIT":
                player = self.players[player_number - 1]
                player["hand"].add_card(self.deck.draw_card())

                score = player["hand"].calculate_score()

                print(
                    f"[SERVER] {player['name']} hits. "
                    f"New hand: {player['hand'].cards} "
                    f"(Score: {score})"
                )

                if score > 21:
                    print(f"[SERVER] {player['name']} busts!")
                    self.advance_turn()

            elif action == "STAND":
                print(
                    f"[SERVER] {self.players[player_number - 1]['name']} "
                    f"stands."
                )
                self.advance_turn()

            else:
                return {
                    "type": "ERROR",
                    "message": "Invalid action. Choose HIT or STAND."
                }

            return self.get_game_update()

    def advance_turn(self):
        """Advance the FSM to the next player's turn or dealer."""
        if self.fsm.state == "PLAYER_1_TURN":
            self.fsm.transition_to("PLAYER_2_TURN")

        elif self.fsm.state == "PLAYER_2_TURN":
            self.fsm.transition_to("DEALER_TURN")
            self.play_dealer_turn()

            self.fsm.transition_to("ROUND_COMPLETE")
            self.fsm.transition_to("GAME_OVER")

    def play_dealer_turn(self):
        """Dealer draws until reaching at least 17."""
        print("[SERVER] Dealer's turn begins.")

        while self.dealer_hand.calculate_score() < 17:
            card = self.deck.draw_card()
            self.dealer_hand.add_card(card)

            print(
                f"[SERVER] Dealer draws {card}. "
                f"Score: {self.dealer_hand.calculate_score()}"
            )

        print(
            f"[SERVER] Dealer stands at "
            f"{self.dealer_hand.calculate_score()}."
        )

    def get_game_update(self):
        """Build a game update for both players."""
        game_over = self.fsm.state == "GAME_OVER"

        if self.fsm.state == "PLAYER_1_TURN":
            current_player = 1
        elif self.fsm.state == "PLAYER_2_TURN":
            current_player = 2
        else:
            current_player = None

        players = []

        for player in self.players:
            hand = player["hand"]

            players.append({
                "name": player["name"],
                "player_number": player["player_number"],
                "hand": hand.cards,
                "score": hand.calculate_score(),
                "bust": hand.is_bust()
            })

        dealer_cards = (
            self.dealer_hand.cards
            if game_over
            else self.dealer_hand.cards[:1]
        )

        update = {
            "type": "STATE_UPDATE",
            "state": self.fsm.state,
            "current_player": current_player,
            "players": players,
            "dealer_hand": dealer_cards
        }

        if game_over:
            update["dealer_score"] = self.dealer_hand.calculate_score()
            update["result"] = self.get_game_result()

        return update

    def get_state_resume(self, player_number):
        """Build the current game state for a reconnecting player."""
        with self.lock:
            update = self.get_game_update()
            update["type"] = "STATE_RESUME"
            update["player_number"] = player_number

            return update

    def get_game_result(self):
        """Determine the round winner."""
        dealer_score = self.dealer_hand.calculate_score()
        dealer_bust = self.dealer_hand.is_bust()

        results = []

        for player in self.players:
            score = player["hand"].calculate_score()

            if player["hand"].is_bust():
                result = "LOSE"
            elif dealer_bust or score > dealer_score:
                result = "WIN"
            elif score < dealer_score:
                result = "LOSE"
            else:
                result = "PUSH"

            results.append({
                "player": player["name"],
                "result": result
            })

        return results

    def submit_replay_vote(self, player_number, play_again):
        """Process a replay vote and start a new round if both agree."""
        with self.lock:
            if self.game_ended:
                return {"action": "END"}

            if self.fsm.state != "GAME_OVER":
                return {
                    "action": "ERROR",
                    "message": "The current round has not finished."
                }

            self.replay_votes[player_number] = play_again

            print(
                f"[SERVER] Player {player_number} voted "
                f"{'YES' if play_again else 'NO'} for another round."
            )

            if not play_again:
                self.game_ended = True
                print("[SERVER] A player declined. Ending the game.")
                return {"action": "END"}

            if not all(
                vote is True for vote in self.replay_votes.values()
            ):
                return {"action": "WAIT"}

            print("[SERVER] Both players agreed to another round.")

            # Reset the previous round while preserving player sessions.
            for player in self.players:
                player["hand"] = Hand()

            self.dealer_hand = Hand()
            self.replay_votes = {1: None, 2: None}

            self.fsm.transition_to("STARTING_GAME")
            self.start_game()
            self.fsm.transition_to("PLAYER_1_TURN")

            # Prepare each player's new-round start message.
            start_messages = []

            for player in self.players:
                start_messages.append({
                    "type": "GAME_START",
                    "player_number": player["player_number"],
                    "players": [p["name"] for p in self.players],
                    "state": self.fsm.state,
                    "hand": player["hand"].cards,
                    "score": player["hand"].calculate_score(),
                    "dealer_upcard": self.dealer_hand.cards[0]
                })

            return {
                "action": "START",
                "start_messages": start_messages,
                "update": self.get_game_update()
            }


def parse_arguments():
    parser = argparse.ArgumentParser(description="Blackjack Game Server")
    parser.add_argument(
        "-p", "--port",
        type=int,
        required=True,
        help="Port number for the server to listen on"
    )
    return parser.parse_args()


def broadcast_message(lobby, message):
    """Send a message to every currently connected player."""
    with lobby.send_lock:
        for player in lobby.players:
            if not player["connected"]:
                continue

            try:
                send_message(player["connection"], message)

            except (ConnectionError, OSError, ValueError):
                print(
                    f"[SERVER] Could not send update to {player['name']}"
                )

                lobby.disconnect_player(
                    player["player_number"],
                    player["connection"]
                )


def broadcast_new_round(lobby, result):
    """Send each player their new hand, followed by the shared update."""
    with lobby.send_lock:
        for player, start_message in zip(
            lobby.players, result["start_messages"]
        ):
            if not player["connected"]:
                continue

            try:
                send_message(player["connection"], start_message)
                send_message(player["connection"], result["update"])

            except (ConnectionError, OSError, ValueError):
                print(
                    f"[SERVER] Could not start new round for "
                    f"{player['name']}"
                )

                lobby.disconnect_player(
                    player["player_number"],
                    player["connection"]
                )


def handle_client(connection, address, lobby):
    print(f"[SERVER] Connection received from {address}")

    player_number = None

    try:
        message = receive_message(connection)

        if message.get("type") != "CONNECT":
            send_message(connection, {
                "type": "ERROR",
                "message": "Expected CONNECT message"
            })
            return

        player_name = message.get("player_name", "Player")

        registration = lobby.register_player(
            player_name, address, connection
        )

        if registration is None:
            send_message(connection, {
                "type": "ERROR",
                "message": (
                    "Connection rejected. The player may already be "
                    "connected, the reconnect window may have expired, "
                    "or the game already has two players."
                )
            })

            print(f"[SERVER] Rejected connection from {address}")
            return

        player_number, is_reconnect = registration

        if is_reconnect and lobby.game_started.is_set():
            resume_message = lobby.get_state_resume(player_number)
            send_message(connection, resume_message)

            print(
                f"[SERVER] Sent STATE_RESUME to Player {player_number}"
            )

        else:
            send_message(connection, {
                "type": "WAITING_FOR_PLAYERS",
                "player_number": player_number,
                "message": "Waiting for another player..."
            })

            print(
                f"[SERVER] {player_name} is waiting for another player"
            )

            lobby.game_started.wait()

            if not lobby.is_current_connection(player_number, connection):
                print(
                    f"[SERVER] Old connection handler stopped for "
                    f"Player {player_number}"
                )
                return

            send_message(
                connection,
                lobby.get_game_start_message(player_number)
            )

            print(
                f"[SERVER] Sent GAME_START to Player {player_number}"
            )

            send_message(connection, lobby.get_game_update())

        while True:
            message = receive_message(connection)
            message_type = message.get("type")

            if message_type == "DISCONNECT":
                send_message(connection, {
                    "type": "DISCONNECT_ACK"
                })

                lobby.disconnect_player(player_number, connection)
                break

            elif message_type == "MOVE":
                action = message.get("action", "").upper()

                response = lobby.process_action(
                    player_number, action
                )

                if response.get("type") == "ERROR":
                    send_message(connection, response)
                else:
                    broadcast_message(lobby, response)

            elif message_type == "REPLAY":
                play_again = message.get("play_again") is True

                result = lobby.submit_replay_vote(
                    player_number, play_again
                )

                if result["action"] == "WAIT":
                    send_message(connection, {
                        "type": "REPLAY_WAIT",
                        "message": (
                            "Waiting for the other player to decide..."
                        )
                    })

                elif result["action"] == "END":
                    broadcast_message(lobby, {
                        "type": "GAME_END",
                        "message": "A player declined another round."
                    })

                elif result["action"] == "START":
                    broadcast_new_round(lobby, result)

                elif result["action"] == "ERROR":
                    send_message(connection, {
                        "type": "ERROR",
                        "message": result["message"]
                    })

            else:
                send_message(connection, {
                    "type": "ERROR",
                    "message": "Unexpected message"
                })

    except (ConnectionError, ValueError, OSError) as error:
        print(
            f"[SERVER] Connection error with {address}: {error}"
        )

    finally:
        if player_number is not None:
            lobby.disconnect_player(player_number, connection)

        connection.close()


def start_server(port):
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_socket.bind(("0.0.0.0", port))
    server_socket.listen(5)

    lobby = GameLobby()

    print(f"[SERVER] Listening on 0.0.0.0:{port}")
    print("[SERVER] Waiting for players...")

    try:
        while True:
            connection, address = server_socket.accept()

            client_thread = threading.Thread(
                target=handle_client,
                args=(connection, address, lobby),
                daemon=True
            )

            client_thread.start()

    except KeyboardInterrupt:
        print("\n[SERVER] Shutting down...")

    finally:
        server_socket.close()


def main():
    args = parse_arguments()
    start_server(args.port)


if __name__ == "__main__":
    main()
