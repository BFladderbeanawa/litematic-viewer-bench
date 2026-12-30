import json, zipfile, io
from PIL import Image
from generate import COLORS, WOODS

colors = ('faf6de ff9229 e456b7 6cd4ff ffdd4d 97d138 ff899d 4e5565 b4bab5 11bfc2 9545c6 3659c2 915530 548238 e23d45 1d2337').split()
woods = 'ad7156 74443f f8cf8e 9e7274 f2713b 56372f'.split()
with zipfile.ZipFile('StressColors.zip', 'w', compression=zipfile.ZIP_DEFLATED) as pack:
    def emit(path, obj):
        pack.writestr(path, json.dumps(obj,separators=(',',':')))
    emit('pack.mcmeta',{'pack':{'pack_format':15,'description':'RaXhine stress test - geometric color swatches'}})
    def texture(name,color,glass=False):
        rgb=bytes.fromhex(color)
        img=Image.new('RGBA',(16,16))
        for x in range(16):
            for y in range(16):
                edge = x in (0,15) or y in (0,15)
                factor=0.79 if edge else 0.93+0.07*((x+2*y)%5)/4
                img.putpixel((x,y),(*[round(v*factor) for v in rgb],(180 if edge else 80) if glass else 255))
        data=io.BytesIO(); img.save(data,'PNG');pack.writestr('assets/minecraft/textures/block/'+name+'.png',data.getvalue())
    def box(p,q,cull=False):
        faces={d:{'texture':'#paint',**({'cullface':d} if cull else {})} for d in ('up','down','north','south','east','west')}
        return {'from':p,'to':q,'faces':faces}
    def model(name,elements,tex):
        model_id='minecraft:block/'+name
        emit('assets/minecraft/models/block/'+name+'.json',{'textures':{'paint':'minecraft:block/'+tex,'particle':'#paint'},'elements':elements})
        return {'model':model_id}
    def cube(name,color,glass=False):
        texture(name,color,glass)
        emit('assets/minecraft/blockstates/'+name+'.json',{'variants':{'':model(name,[box([0,0,0],[16,16,16],True)],name)}})
    cube('stone','848996')
    for name,color in zip(COLORS,colors):
        cube(name+'_concrete',color);cube(name+'_stained_glass',color,True)
    for wood,color in zip(WOODS,woods):
        name=wood+'_fence';texture(name,color)
        parts=[{'apply':model(name,[box([6,0,6],[10,16,10])],name)}]
        for d,(x,z,X,Z) in zip(('north','south','east','west'),((7,0,9,6),(7,10,9,16),(10,7,16,9),(0,7,6,9))):
            parts.append({'when':{d:'true'},'apply':model(name+'_'+d,[box([x,y,z],[X,y+3,Z]) for y in (4,11)],name)})
        emit('assets/minecraft/blockstates/'+name+'.json',{'multipart':parts})
    texture('oak_sign', 'b8945f')
    sign_el = [box([7,0,7],[9,8,9]), box([1,8,7],[15,16,9])]
    sign_m = model('oak_sign', sign_el, 'oak_sign')
    emit('assets/minecraft/blockstates/oak_sign.json', {'variants': {f'rotation={r}': sign_m for r in range(16)}})
