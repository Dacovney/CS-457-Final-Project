import argparse
import socket
import sys

from protocol import send_message, receive_message


def parse_arguments():
    parser = argparse.ArgumentParser(description="Blackjack Game Client")
    parser.add_argument(
        "-i", "--ip",
        required=True,
        help="Server DNS hostname or IP address"
    )
    parser.add_argument(
        "-p", "--port",
        type=int,
        required=True,
        help="Server port number"
    )
    parser.add_argument(
        "-n", "--name",
        default="Player",
        help="Player name"
    )
    return parser.parse_args()


def display_game_update(update, my_player_number):
    print("\n========== BLACKJACK ==========")

    for player in update["players"]:
        print(f"\n{player['name']} (Player {player['player_number']}):")

        for rank, suit in player["hand"]:
            print(f"  {rank} of {suit}")

        print(f"Score: {player['score']}")

        if player["bust"]:
            print("BUST!")

    print("\nDealer's hand:")

    for rank, suit in update["dealer_hand"]:
        print(f"  {rank} of {suit}")

    if update["state"] == "GAME_OVER":
        print(f"Dealer score: {update['dealer_score']}")

        print("\n========== RESULTS ==========")

        for result in update["result"]:
            print(f"{result['player']}: {result['result']}")

        print("=============================")

    elif update["current_player"] == my_player_number:
        print("\n[CLIENT] It is your turn!")

    else:
        current_player = update["current_player"]
        print(f"\n[CLIENT] Waiting for Player {current_player}...")

    print("===============================")


def display_game_start(response):
    print("\n========== NEW ROUND ==========")
    print(f"[CLIENT] You are Player {response.get('player_number')}")
    print(f"[CLIENT] Game state: {response.get('state')}")

    print("\nYour hand:")

    for rank, suit in response.get("hand", []):
        print(f"  {rank} of {suit}")

    print(f"Your score: {response.get('score')}")

    rank, suit = response.get("dealer_upcard")
    print(f"\nDealer is showing: {rank} of {suit}")

    print("===============================")


def ask_player_action(client_socket):
    while True:
        action = input("\nChoose HIT or STAND: ").strip().upper()

        if action in ("HIT", "STAND"):
            send_message(client_socket, {
                "type": "MOVE",
                "action": action
            })
            return

        print("Invalid choice. Enter HIT or STAND.")


def ask_replay_question(client_socket):
    while True:
        choice = input(
            "\nPlay another round? (yes/no): "
        ).strip().lower()

        if choice in ("yes", "y"):
            send_message(client_socket, {
                "type": "REPLAY",
                "play_again": True
            })

            print("[CLIENT] You voted YES.")
            return

        elif choice in ("no", "n"):
            send_message(client_socket, {
                "type": "REPLAY",
                "play_again": False
            })

            print("[CLIENT] You voted NO.")
            return

        print("Please enter yes or no.")


def disconnect_from_server(client_socket):
    try:
        send_message(client_socket, {"type": "DISCONNECT"})
        response = receive_message(client_socket)
        print(f"[CLIENT] Received: {response}")

    except (ConnectionError, OSError, ValueError):
        print("[CLIENT] Connection closed.")


def connect_to_server(hostname, port, player_name):
    try:
        server_ip = socket.gethostbyname(hostname)

    except socket.gaierror:
        print(f"[ERROR] Unable to resolve DNS hostname '{hostname}'.")
        print(
            "Please check your Cisco router DNS configuration "
            "('ip dns server' / 'ip host') or verify domain spelling."
        )
        sys.exit(1)

    print(f"[CLIENT] Resolved {hostname} to {server_ip}")

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client_socket:
            client_socket.connect((server_ip, port))
            print(f"[CLIENT] Connected to {server_ip}:{port}")

            send_message(client_socket, {
                "type": "CONNECT",
                "player_name": player_name
            })

            print(f"[CLIENT] Sent CONNECT as {player_name}")

            response = receive_message(client_socket)
            pending_message = None
            my_player_number = None

            if response.get("type") == "ERROR":
                print(f"[ERROR] {response.get('message')}")
                return

            if response.get("type") == "WAITING_FOR_PLAYERS":
                my_player_number = response.get("player_number")

                print(
                    f"[CLIENT] Registered as Player {my_player_number}"
                )
                print(
                    f"[CLIENT] {response.get('message')}"
                )

                response = receive_message(client_socket)

                if response.get("type") != "GAME_START":
                    print(f"[ERROR] Unexpected server response: {response}")
                    return

                my_player_number = response.get("player_number")
                display_game_start(response)

            elif response.get("type") == "STATE_RESUME":
                my_player_number = response.get("player_number")

                print(
                    f"[CLIENT] Reconnected as Player {my_player_number}!"
                )
                print("[CLIENT] Restoring your previous game state...")

                pending_message = response

            else:
                print(f"[ERROR] Unexpected server response: {response}")
                return

            while True:
                if pending_message is not None:
                    message = pending_message
                    pending_message = None
                else:
                    message = receive_message(client_socket)

                message_type = message.get("type")

                if message_type in ("STATE_UPDATE", "STATE_RESUME"):
                    display_game_update(message, my_player_number)

                    if message.get("state") == "GAME_OVER":
                        ask_replay_question(client_socket)

                    elif message.get("current_player") == my_player_number:
                        ask_player_action(client_socket)

                elif message_type == "GAME_START":
                    display_game_start(message)

                elif message_type == "REPLAY_WAIT":
                    print(
                        "\n[CLIENT] "
                        f"{message.get('message')}"
                    )

                elif message_type == "GAME_END":
                    print(
                        "\n[CLIENT] Game ended. "
                        f"{message.get('message')}"
                    )
                    break

                elif message_type == "ERROR":
                    print(f"[ERROR] {message.get('message')}")

                    # Allow the player to retry if an action was rejected.
                    ask_player_action(client_socket)

                else:
                    print(f"[CLIENT] Unexpected message: {message}")
                    break

            print("\n[CLIENT] Disconnecting...")
            disconnect_from_server(client_socket)

    except OSError as error:
        print(f"[ERROR] Unable to connect to server: {error}")
        sys.exit(1)

    except (ConnectionError, ValueError) as error:
        print(f"[ERROR] Communication failed: {error}")
        sys.exit(1)


def main():
    args = parse_arguments()
    print("[CLIENT] Blackjack Client Started")
    connect_to_server(args.ip, args.port, args.name)


if __name__ == "__main__":
    main()
