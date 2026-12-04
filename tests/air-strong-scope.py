"""Убирает только закреплённые вставки Strong для прежнего trace AST guard."""
import ast
import copy
import hashlib
from collections import Counter
from pathlib import Path

HERE=Path(__file__).resolve().parent
FIXTURE=HERE/'fixtures/strong'
PILOT_SHA='0f660238d2e8dd96a81281be6cdce0af1452c54a3f16a49ae6e8ad77ad0a3c09'
LOADER_SHA='d079cea82273230159b2bac2299ebdd0f15c1f66496b889404cd0bd0e512b3f3'
key=lambda node:ast.dump(node,include_attributes=False)


REMOVE=[
    'device = self.session.devices','device = self.devices',
    'scope = self.session.noise_scope(device,self)','scope = self.noise_scope(device)',
    'if filtered is None:\n    continue','pcm, strong_hint = filtered',
    'if self.session.strong_factory:\n    codecs[distant].strong_hint(strong_hint)',
    'if self.strong_factory:\n    codec.strong_hint(strong_hint)',
    'if strong_factory is None:\n    strong_factory = _optional_strong_factory()',
    'self.strong_factory = strong_factory','self.strong_scope = None','self.strong_loading = None',
    'if strong_factory:\n    self.noise.on_strong = self.ensure_strong_preload',
    'if self.strong_factory:\n    await self.close_strong()',
    '''if self.strong_factory:
        mode = self.noise.mode
        await self.close_strong()
        self.noise = self.strong_factory(MicrophoneFilter)
        self.noise.on_strong = self.ensure_strong_preload
        self.noise.configure(mode)
        self.ensure_strong_preload()''',
]
REPLACE=[
    ('filtered = await self.session.filter_microphone(pcm,device,self,scope)','pcm = self.session.noise.process(pcm)'),
    ('filtered = await self.filter_microphone(pcm,device,None,scope)','pcm = self.noise.process(pcm)'),
    ('self.noise = strong_factory(MicrophoneFilter) if strong_factory else MicrophoneFilter()','self.noise = MicrophoneFilter()'),
]
LOCATIONS=[
    {('Room','broadcast')},{('Session','send')},
    {('Room','broadcast')},{('Session','send')},
    {('Room','broadcast'),('Session','send')},{('Room','broadcast'),('Session','send')},
    {('Room','broadcast')},{('Session','send')},{('Session','__init__')},
    {('Session','__init__')},{('Session','__init__'),('Session','leave')},{('Session','__init__')},
    {('Session','__init__')},{('Session','run'),('Session','leave')},{('Session','run')},
]


class StripStrong(ast.NodeTransformer):
    def __init__(self):
        raw=(FIXTURE/'voice-pilot.py').read_bytes()
        if hashlib.sha256(raw).hexdigest()!=PILOT_SHA:raise ValueError('reviewed Strong fixture changed')
        pilot=ast.parse(raw)
        self.methods={}
        for node in pilot.body:
            if isinstance(node,ast.ClassDef):
                for method in node.body:
                    if isinstance(method,(ast.FunctionDef,ast.AsyncFunctionDef)) and method.name in ('strong_hint','ensure_strong_preload','close_strong','noise_scope','same_noise_scope','filter_microphone'):
                        self.methods[(node.name,method.name)]=key(method)
        hook=(FIXTURE/'voice-hook.py').read_bytes()
        if hashlib.sha256(hook).hexdigest()!='4895c07a3287b3874921c81c9870a6e62ddcbaa7de68ab6ca00fdc91dfdda3c8':raise ValueError('loader hook changed')
        self.hook=key(ast.parse(hook.decode().replace('__LOADER_SHA__',LOADER_SHA)).body[0])
        self.remove={key(ast.parse(text).body[0]):(i,locations) for i,(text,locations) in enumerate(zip(REMOVE,LOCATIONS))}
        self.replace={key(ast.parse(a).body[0]):(i,ast.parse(b).body[0],location) for i,((a,b),location) in enumerate(zip(REPLACE,(('Room','broadcast'),('Session','send'),('Session','__init__'))))}
        self.owner=None
        self.current_method=None
        self.counts=Counter()
        self.expected=Counter()
        for i,locations in enumerate(LOCATIONS):
            for location in locations:self.expected[('remove',i,location)]=1
        for i,location in enumerate((('Room','broadcast'),('Session','send'),('Session','__init__'))):self.expected[('replace',i,location)]=1
        for pair in self.methods:self.expected[('method',pair)]=1
        for label in ('hook','signature','leave-reset','state-dict'):self.expected[(label,)]=1
        for location in (('Room','broadcast'),('Session','send')):self.expected[('read',location)]=1

    def visit(self,node):
        token=key(node)
        location=(self.owner,self.current_method)
        if token in self.remove:
            index,locations=self.remove[token]
            if location in locations:
                self.counts[('remove',index,location)]+=1
                return None
        if token in self.replace:
            index,replacement,expected=self.replace[token]
            if location==expected:
                self.counts[('replace',index,location)]+=1
                return copy.deepcopy(replacement)
        return super().visit(node)

    def visit_ClassDef(self,node):
        prior,self.owner=self.owner,node.name
        node=self.generic_visit(node);self.owner=prior
        return node

    def method(self,node):
        if node.name=='_optional_strong_factory' and self.owner is None:
            if key(node)!=self.hook:raise ValueError('optional loader differs')
            self.counts[('hook',)]+=1
            return None
        pair=(self.owner,node.name)
        if pair in self.methods:
            if key(node)!=self.methods[pair]:raise ValueError('reviewed Strong method differs')
            self.counts[('method',pair)]+=1
            return None
        if pair==('Session','__init__') and node.args.kwonlyargs:
            if key(node.args)!=key(ast.parse('def f(self, *, strong_factory=None): pass').body[0].args):raise ValueError('Strong signature differs')
            node.args=ast.parse('def f(self): pass').body[0].args
            self.counts[('signature',)]+=1
        if pair==('Session','leave') and node.body and key(node.body[0])==key(ast.parse('self.noise.reset()').body[0]):
            node.body.pop(0)
            self.counts[('leave-reset',)]+=1
        prior,self.current_method=self.current_method,node.name
        node=self.generic_visit(node)
        self.current_method=prior
        return node

    visit_FunctionDef=method
    visit_AsyncFunctionDef=method

    def visit_Await(self,node):
        location=(self.owner,self.current_method)
        if location in (('Room','broadcast'),('Session','send')) and key(node)==key(ast.parse('await device.read()',mode='eval').body):
            self.counts[('read',location)]+=1
            expression='await self.session.devices.read()' if self.owner=='Room' else 'await self.devices.read()'
            return ast.parse(expression,mode='eval').body
        return self.generic_visit(node)

    def visit_Dict(self,node):
        expected=key(ast.parse('{"noiseProcessing": self.noise.status()} if self.strong_factory else {}',mode='eval').body)
        pairs=[]
        for name,value in zip(node.keys,node.values):
            if (self.owner,self.current_method)==('Session','state') and name is None and key(value)==expected:
                self.counts[('state-dict',)]+=1
            else:pairs.append((name,value))
        node.keys=[name for name,value in pairs];node.values=[value for name,value in pairs]
        return self.generic_visit(node)


def strip_strong(tree):
    transform=StripStrong()
    result=transform.visit(copy.deepcopy(tree))
    if transform.counts and transform.counts!=transform.expected:
        raise ValueError('Strong scope occurrence counts differ')
    return ast.fix_missing_locations(result)
