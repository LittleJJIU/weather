import socket


class UltrasonicReceiver:
    """
    A class to receive ultrasonic data via UDP.
    """

    def __init__(self, host="192.168.123.15", port=9301, buffer_size=1024):
        """
        Initialize the UDP socket for receiving ultrasonic data.
        :param host: The IP address to bind the receiver.
        :param port: The port to bind the receiver.
        :param buffer_size: The maximum size of the received data buffer.
        """
        self.host = host
        self.port = port
        self.buffer_size = buffer_size
        self.socket = None

        # Setup UDP socket
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((self.host, self.port))
        print(f"Listening for ultrasonic data on {self.host}:{self.port}")

    def receive_data(self):
        """
        Receive data from the UDP socket and update the latest ultrasonic data.
        :return: Updated ultrasonic distances as a list [front, right, left, back].
        """
        try:
            data, addr = self.socket.recvfrom(self.buffer_size)
            decoded = data.decode('utf-8')
            #print(f"Received data from {addr}: {decoded}")
            # Parse the ultrasonic data
            parts = decoded.split(",")
            self.latest_data = [float(parts[i].split('=')[1]) for i in range(5)]  # Update distances
            #print(self.latest_data)
            return self.latest_data
        except (socket.error, IndexError, ValueError) as e:
            print(f"Error receiving or parsing data: {e}")
            return self.latest_data

    def close(self):
        """
        Close the UDP socket.
        """
        if self.socket:
            self.socket.close()
            print("UDP socket closed.")


if __name__ == "__main__":
    # Example usage
    receiver = UltrasonicReceiver(host="192.168.123.15", port=9301)

    try:
        while True:
            ultrasonic_data = receiver.receive_data()
            if ultrasonic_data:
                # Process received ultrasonic data
                print(f"Ultrasonic Data: {ultrasonic_data}")
    except KeyboardInterrupt:
        print("Stopping receiver.")
    finally:
        receiver.close()
