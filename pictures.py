"""The film: the frame between its neighbours and, last, the clearest one of the night, all at one brightness.
The captions are numbers only, so that they read the same in every language."""
from __future__ import annotations
import base64,io,math
import numpy as np
from PIL import Image,ImageDraw,ImageFont

BLUE,GREEN,RED,GREY,WHITE='#3584e4','#5bd08a','#ff5c5c','#9a9a9a','#f0f0f0'
def font(size):
    try:return ImageFont.truetype('segoeui.ttf',size)
    except OSError:return ImageFont.load_default(size)
def grey(sample,sky,noise):
    """Faint light is lifted, stars are held back (asinh, Lupton et al. 2004)."""
    return Image.fromarray(np.clip(np.arcsinh((np.nan_to_num(sample)-sky)/noise*.9+.9)/math.asinh(30)*255,0,255).astype(np.uint8))
def star(draw,x,y,r,colour):draw.polygon([(x+(r if k%2==0 else r*.42)*math.sin(k*math.pi/5),y-(r if k%2==0 else r*.42)*math.cos(k*math.pi/5)) for k in range(10)],fill=colour)
def rails(draw,place,step,size,box):
    """Two thin lines beside the trail; the trail itself stays visible. ``place``: direction and distance from the corner."""
    angle,far=place;c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle));w,h=size;scale=box[0]/w
    for off in(-1,1):
        rho=far+off*9/scale;ends=[]
        if abs(s)>1e-3:ends+=[(x,(rho-x*c)/s) for x in(0,w-1)]
        if abs(c)>1e-3:ends+=[((rho-y*s)/c,y) for y in(0,h-1)]
        ends=[(x,y) for x,y in ends if -.5<=x<=w and -.5<=y<=h]
        if len(ends)>1:a=min(ends);b=max(ends);draw.line([(a[0]*scale,a[1]*scale),(b[0]*scale,b[1]*scale)],fill=RED,width=1)
def film(cells):
    """``cells``: dict(sample, sky, time, count, mark: 'this'|'best'|'', place). A PNG as a data address."""
    noise=float(np.median([c['noise'] for c in cells]));h,w=cells[0]['sample'].shape;tall=h>=w;across=6 if tall else 3
    width=164 if tall else 326;height=round(width*h/w);height=min(height,300);width=round(height*w/h);small=font(13);rows=math.ceil(len(cells)/across);step=(width+6,height+42)
    out=Image.new('RGB',(across*step[0]-6,rows*step[1]-2),'#1e1e1e');draw=ImageDraw.Draw(out)
    for k,c in enumerate(cells):
        x,y=k%across*step[0],k//across*step[1];a=c['sample'];picture=grey(a,c['sky'],noise).resize((width,height),Image.LANCZOS).convert('RGB')
        if c.get('place'):rails(ImageDraw.Draw(picture),c['place'],1,(a.shape[1],a.shape[0]),(width,height))
        out.paste(picture,(x,y+20));tone=WHITE if c['mark']=='this' else GREEN if c['mark']=='best' else GREY;draw.text((x,y),c['time'],font=small,fill=tone);star(draw,x+6,y+height+30,6,tone);draw.text((x+16,y+height+21),str(c['count']),font=small,fill=tone)
        if c['mark']:draw.rectangle([x,y+20,x+width-1,y+19+height],outline=BLUE if c['mark']=='this' else GREEN,width=2)
    b=io.BytesIO();out.quantize(128,dither=Image.Dither.NONE).save(b,'PNG',optimize=True);return 'data:image/png;base64,'+base64.b64encode(b.getvalue()).decode()
