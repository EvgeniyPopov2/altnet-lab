"""Remove only the reviewed optional feedback integration for older AST guards.

New protocol classes are checked by their dedicated tests. This normalizer keeps
all prior PCM, pacing, Pulse buffers and recovery assertions in the old guards.
It does not replace a whole existing function or class with a trusted fixture.
"""
import ast
import copy


def key(node):
    return ast.dump(node, include_attributes=False)


REMOVE = [
    'PLAYOUT_FEEDBACK = struct.Struct("!4sIQQQQQQ")',
    'PLAYOUT_FEEDBACK_MAX_AGE_NS = 200_000_000',
    'self.started_at = 0.',
    'self.native_feedback = native_feedback',
    '''if self.started and self.native_feedback is not None:
        actual = self.native_feedback(self.started_at, self.runs[0]*20, now)
        if actual is not None:
            return actual''',
    '''if not self.started:
        self.started_at = now''',
    'feedback = not recording and "--feedback" in args',
    'proc.air_feedback = feedback',
    '''if feedback:
        os.set_blocking(proc.stdout.fileno(), False)''',
    'self.feedback_expected = getattr(self.playback, "air_feedback", False) is True',
    'self.feedback = None',
    '''if self.feedback_expected and self.feedback is None:
        try:
            self.feedback = PlaybackFeedback(self, self.playback)
        except (OSError, ValueError, RuntimeError, NotImplementedError):
            self.feedback = PlayerFeedback()
            self.feedback.invalidate()''',
    '''if self.feedback is not None:
        self.feedback.close()
        self.feedback = None''',
    'feedback_state = None',
    '''if feedback_state is not None:
        feedback_state.underflow()''',
    '''if feedback:
        feedback_state = PulseFeedback(lib, stream)''',
    '''if feedback_state is not None:
        feedback_state.poll()''',
    '''if feedback_state is not None:
        feedback_state.close()''',
]
REPLACE = [
    ('PlayoutReserve(getattr(output, "reserve_feedback", None))', 'PlayoutReserve()'),
    ('subprocess.PIPE if recording or feedback else subprocess.DEVNULL',
     'subprocess.PIPE if recording else subprocess.DEVNULL'),
    ('[program, "-IB", str(Path(__file__).with_name("air_playout.py")), "--feedback", sink]',
     '[program, "-IB", str(Path(__file__).with_name("air_playout.py")), sink]'),
]
PLAYER_MAIN = '''if len(sys.argv) == 3 and sys.argv[1] == "--feedback":
    play(sys.argv[2], feedback=True)
elif len(sys.argv) == 2:
    play(sys.argv[1])
else:
    raise ValueError("Invalid player arguments")'''


class StripFeedback(ast.NodeTransformer):
    def __init__(self, filename):
        self.filename = filename
        self.owner = None
        self.remove = {key(ast.parse(text).body[0]) for text in REMOVE}
        self.replace = {key(ast.parse(a, mode='eval').body): ast.parse(b, mode='eval').body
                        for a, b in REPLACE}
        self.replace[key(ast.parse(PLAYER_MAIN).body[0])] = ast.parse('play(sys.argv[1])').body[0]

    def visit(self, node):
        token = key(node)
        if token in self.remove:
            return None
        if token in self.replace:
            return copy.deepcopy(self.replace[token])
        return super().visit(node)

    def visit_Import(self, node):
        if self.filename == 'air_playout.py' and key(node) == key(ast.parse('import struct').body[0]):
            return None
        return node

    def visit_ClassDef(self, node):
        names = ('PlayerFeedback', 'PlaybackFeedback') if self.filename == 'voice_transport.py' else ('PulseFeedback',)
        if node.name in names:
            return None
        prior, self.owner = self.owner, node.name
        node = self.generic_visit(node)
        self.owner = prior
        return node

    def visit_FunctionDef(self, node):
        if self.filename == 'voice_transport.py' and self.owner == 'Pulse' and node.name == 'reserve_feedback':
            return None
        if self.owner == 'PlayoutReserve' and node.name == '__init__' and len(node.args.args) == 2:
            expected = ast.parse('def __init__(self, native_feedback=None): pass').body[0].args
            if key(node.args) != key(expected):
                raise ValueError('Unexpected reserve integration signature')
            node.args = ast.parse('def __init__(self): pass').body[0].args
        if self.filename == 'air_playout.py' and self.owner is None and node.name == 'play' and node.args.kwonlyargs:
            expected = ast.parse('def play(sink, *, feedback=False): pass').body[0].args
            if key(node.args) != key(expected):
                raise ValueError('Unexpected player integration signature')
            node.args = ast.parse('def play(sink): pass').body[0].args
        return self.generic_visit(node)

    def visit_Dict(self, node):
        additions = {
            'stream_update_timing_info': '(P, [P, Success, P])',
            'operation_cancel': '(None, [P])',
        }
        keep = []
        for i, (name, value) in enumerate(zip(node.keys, node.values)):
            if self.filename == 'air_playout.py' and isinstance(name, ast.Constant) and name.value in additions:
                expected = ast.parse(additions[name.value], mode='eval').body
                if key(value) != key(expected):
                    raise ValueError('Unexpected feedback ABI')
            else:
                keep.append(i)
        node.keys, node.values = [node.keys[i] for i in keep], [node.values[i] for i in keep]
        return self.generic_visit(node)


def strip_feedback(tree, filename):
    return ast.fix_missing_locations(StripFeedback(filename).visit(copy.deepcopy(tree)))
