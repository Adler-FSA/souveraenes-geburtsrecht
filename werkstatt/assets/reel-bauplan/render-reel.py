#!/usr/bin/env python3
"""Render an already reviewed cue plan, using the approved Reel 05/06 layout.

This does not choose illustrations, estimate singing times, edit a song, or publish anything.
Dependencies: Python 3, Pillow, ffmpeg/ffprobe, Liberation Serif Regular.
Use original chapter illustrations and the original Suno audio input.
"""
import argparse
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent
W, H, FPS = 1080, 1920, 25
PAPER = (239, 235, 229)
GOLD = (216, 191, 143)

def run(args):
    subprocess.run([str(x) for x in args], check=True)

def probe(path):
    return json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)
    ]))

def centered(img, text, y, font, fill, max_width=936):
    draw=ImageDraw.Draw(img)
    box=draw.textbbox((0,0),text,font=font)
    width=box[2]-box[0]
    if width>max_width:
        raise ValueError(f'Line too long; review its line breaks: {text}')
    draw.text(((W-width)/2-box[0],y-box[1]),text,font=font,fill=fill)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--audio', type=Path, required=True)
    parser.add_argument('--illustrationen', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--font', type=Path, required=True, help='Path to LiberationSerif-Regular.ttf')
    args=parser.parse_args()
    if args.out.exists():
        raise FileExistsError(f'Refusing to overwrite: {args.out}')
    p=json.loads(args.plan.read_text(encoding='utf-8'))
    if (p['width'],p['height'],p['fps'])!=(W,H,FPS):
        raise ValueError('This template requires 1080 x 1920 at 25 fps.')
    tracks=probe(args.audio)['streams']
    audio=next(s for s in tracks if s['codec_type']=='audio')
    duration=float(audio['duration'])
    if abs(duration-float(p['audio_duration_seconds']))>0.04:
        raise ValueError('Song duration differs from the reviewed plan; stop and recheck.')
    scenes=p['scenes']
    starts=[round(float(s['start'])*FPS) for s in scenes]
    # At exactly 25 fps, rounding to a frame is unavoidable.
    total=round(duration*FPS)
    if not starts or starts[0]!=0 or any(b<=a for a,b in zip(starts,starts[1:]+[total])):
        raise ValueError('Cue times must be increasing from 0 to the end of the song.')
    first_close=next((i for i,s in enumerate(scenes) if s['motif']=='29'),len(scenes))
    if first_close==len(scenes) or any(s['motif']!='29' for s in scenes[first_close:]):
        raise ValueError('Use the approved cover/QR closing card as the last scene.')
    f35=ImageFont.truetype(str(args.font),35)
    f45=ImageFont.truetype(str(args.font),45)
    f48=ImageFont.truetype(str(args.font),48)
    base=Image.open(BASE/'szene.png').convert('RGB')
    end=Image.open(BASE/'abschluss.png').convert('RGB')
    if base.size!=(W,H) or end.size!=(W,H):
        raise ValueError('Template dimensions changed.')
    centered(base,p['song_title'],213,f35,PAPER)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='reel-render-') as tmp:
        tmp=Path(tmp)
        for i,s in enumerate(scenes):
            motif=s['motif']; lines=s['lines']
            if motif=='29':
                if len(lines) not in (1,2):
                    raise ValueError('Use one or two centered lines for the closing message.')
                im=end.copy()
                for j,line in enumerate(lines):
                    centered(im,line,(155 if len(lines)==1 and s.get('closing_layout')!='two_lines' else 127)+j*52,f48,GOLD)
            else:
                if not (motif.isdecimal() and len(motif)==2 and 1<=int(motif)<=28):
                    raise ValueError(f'Invalid chapter motif: {motif}')
                if len(lines)>2:
                    raise ValueError('Use at most two lyric lines per scene.')
                original=args.illustrationen/f'kapitel-{motif}.png'
                im=base.copy()
                art=Image.open(original).convert('RGB')
                if art.width*3!=art.height*2:
                    raise ValueError(f'Unexpected aspect ratio: {original}')
                im.paste(art.resize((732,1098),Image.Resampling.LANCZOS),(174,310))
                for j,line in enumerate(lines):
                    centered(im,line,1500+j*50,f45,PAPER,max_width=900)
            im.save(tmp/f'scene-{i:02d}.png',compress_level=4)
        file=tmp/'timeline.ffconcat'
        with file.open('w') as f:
            f.write('ffconcat version 1.0\n')
            for i,(a,b) in enumerate(zip(starts,starts[1:]+[total])):
                f.write(f"file 'scene-{i:02d}.png'\nduration {(b-a)/FPS:.6f}\n")
            f.write(f"file 'scene-{len(scenes)-1:02d}.png'\n")
        # Video-only render. Mux the complete audio in a separate pass;
        # never let the video frame limit cut the final audio samples.
        silent=tmp/'silent.mp4'
        run(['ffmpeg','-v','error','-f','concat','-safe','0','-i',file,
             '-vf','fps=25,format=yuv420p','-frames:v',total,
             '-c:v','libx264','-preset','medium','-crf','16','-profile:v','main',
             '-level:v','4.1','-color_range','tv','-threads','4','-an',silent])
        result=tmp/'result.mp4'
        run(['ffmpeg','-v','error','-i',silent,'-i',args.audio,'-map','0:v:0','-map','1:a:0',
             '-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',result])
        # Technical QA: metadata and full decode, then manually review every cue/lyric and the final QR.
        run(['ffmpeg','-v','error','-xerror','-i',result,'-f','null','-'])
        report=probe(result)
        output_audio=next(s for s in report['streams'] if s['codec_type']=='audio')
        if abs(float(output_audio['duration'])-duration)>0.04:
            raise ValueError('Output audio duration differs from the source; stop.')
        shutil.copyfile(result,args.out)
        print(json.dumps(report,indent=2))
    print('Rendered for review only. Obtain approval before adding to the workshop.')

if __name__=='__main__':
    main()
