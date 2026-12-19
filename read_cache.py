"""Short-lived, bounded coalescing for observational reads only.

Never use this for authorization, mutations, or mutation preflight. Values retain
their original observation timestamps; a failed refresh never serves stale data.
"""
from collections import OrderedDict
from concurrent.futures import Future
from copy import deepcopy
import threading
import time


class ReadCache:
    def __init__(self, capacity=128, clock=time.monotonic):
        self.capacity = capacity
        self.clock = clock
        self.lock = threading.Lock()
        self.values = OrderedDict()
        self.running = {}
        self.generation = 0
        self.submitted = {}

    def clear(self):
        with self.lock:
            self.generation += 1
            self.values.clear()
            self.running.clear()

    def submit(self, executor, key, read, ttl, limit=12):
        """Bound pending probes even if all browsers time out or a write intervenes."""
        with self.lock:
            self.submitted = {k:f for k,f in self.submitted.items() if not f.done()}
            ticket = (self.generation,key)
            if ticket in self.submitted:
                return self.submitted[ticket]
            if len(self.submitted) >= limit:
                return None
            # An earlier generation still counts against the cap but cannot
            # repopulate the current cache after a mutation.
            future = executor.submit(self._probe,ticket,read,ttl)
            self.submitted[ticket] = future
            return future

    def _probe(self, ticket, read, ttl):
        generation,key = ticket
        with self.lock:
            if generation != self.generation:
                raise RuntimeError("Observation superseded")
            value = self.values.get(key)
            if value and value[0] > self.clock():
                return deepcopy(value[1])
        value = read()
        self._store(key,generation,value,ttl)
        return value

    def last_completed(self, key, max_age):
        """Last observation in the current generation, for a pending badge only."""
        with self.lock:
            entry = self.values.get(key)
            if entry and self.clock() - entry[2] <= max_age:
                return deepcopy(entry[1])
            return None

    def _store(self, key, generation, value, ttl):
        with self.lock:
            if generation == self.generation:
                now = self.clock()
                self.values[key] = (now + ttl, deepcopy(value), now)
                self.values.move_to_end(key)
                while len(self.values) > self.capacity:
                    self.values.popitem(last=False)

    def get(self, key, read, ttl):
        with self.lock:
            value = self.values.get(key)
            if value and value[0] > self.clock():
                self.values.move_to_end(key)
                return deepcopy(value[1])
            future = self.running.get(key)
            owner = future is None
            if owner:
                future = Future()
                self.running[key] = future
                generation = self.generation
        if not owner:
            return deepcopy(future.result())
        try:
            value = read()
            self._store(key,generation,value,ttl)
            future.set_result(deepcopy(value))
            return value
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                if self.running.get(key) is future:
                    self.running.pop(key)
