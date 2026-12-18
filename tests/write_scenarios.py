WORDS = "/v1/dictionary/custom-words"


def change_ansible_weight(words):
    next(word for word in words if word["text"] == "Ansible")["weight"] = 1.8


def serve(fake, *, after_first_read=None, after_write=None, drop_readback=False):
    """Run the real fake HTTP server with a concurrent edit or lost reply."""

    class Dictionary(fake.State):
        first_read = True
        lose_reply = False

        def word_list(self):
            snapshot = super().word_list()
            if self.first_read and after_first_read is not None:
                self.first_read = False
                with self.lock:
                    after_first_read(self.words)
            return snapshot

        def write_words(self, payload):
            items = super().write_words(payload)
            if after_write is not None:
                with self.lock:
                    after_write(self.words)
                items = super().word_list()
            self.lose_reply = drop_readback
            return items

    class Handler(fake.Handler):
        def route(self, method, path):
            state = self.server.state
            if method == "GET" and path == WORDS and state.lose_reply:
                state.lose_reply = False
                self.close_connection = True
                return
            return super().route(method, path)

    return fake.serve(state=Dictionary(), handler=Handler)
