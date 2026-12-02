"""Observe only the native client's rendered pictures and private speaker sink."""
import base64
import hashlib
import io
import os
from pathlib import Path
import subprocess
import time

# The acoustic analysis runs alongside the call on a two-vCPU VM.
os.environ["OPENBLAS_NUM_THREADS"]="1"
os.environ["OMP_NUM_THREADS"]="1"
import numpy as np
from PIL import Image

RATE = 16000
PERIOD = 4
SPEECH = {"node1":("Front_Left","Side_Right","Rear_Center"), "node2":("Rear_Right","Front_Center","Side_Left")}


def pcm(path, rate, seconds=None):
    args = ["ffmpeg","-nostdin","-v","error","-i",str(path)]
    if seconds:
        args.extend(["-t",str(seconds)])
    args.extend(["-ac","1","-ar",str(rate),"-f","s16le","-"])
    return np.frombuffer(subprocess.check_output(args),dtype="<i2").astype(float)


def clip(name, rate):
    return [pcm(Path("/usr/share/sounds/alsa") / (word+".wav"),rate) for word in SPEECH[name]]


def compare(raw, speech, offsets_only=False):
    # Locate each distinct spoken phrase by matched filtering. Neighboring
    # keyboard-only windows belong to that same received cycle.
    length = 1 << (len(raw) + max(map(len,speech)) - 2).bit_length()
    spectrum = np.fft.rfft(raw,length)
    power = np.r_[0.,np.cumsum(raw*raw)]
    mask=RATE//2
    templates=[]
    for word_id,word in enumerate(speech):
        if len(word)>len(raw):
            continue
        correlation=np.fft.irfft(spectrum*np.fft.rfft(word[::-1],length),length)
        dots=correlation[len(word)-1:len(raw)]
        energy=np.dot(word,word)
        scores=np.abs(dots)/np.sqrt(np.maximum(1.,power[len(word):]-power[:-len(word)])*energy)
        if not offsets_only:
            scores[:mask]=0
            scores[max(0,len(scores)-RATE):]=0
        templates.append((word_id,scores,dots,energy))
    rows=[]
    starts=[]
    matches=[]
    for _ in range(12):
        if not templates: break
        best=[]
        for word_id,scores,dots,energy in templates:
            k=int(np.argmax(scores))
            best.append((float(scores[k]),k,word_id,abs(dots[k])/energy))
        score,k,word_id,gain=max(best)
        if score<.5: break
        starts.append(k/RATE)
        matches.append((k/RATE,score,word_id))
        for _,scores,_,_ in templates:
            scores[max(0,k-2*RATE):k+2*RATE]=0
        if offsets_only:
            continue
        noise=raw[k-mask:k-RATE//10]
        # Select the loudest 20 ms windows from the same part of each phrase cycle.
        levels=np.mean(noise[:len(noise)//320*320].reshape(-1,320)**2,axis=1)
        rows.append([score,20*np.log10(max(gain,.00001)),10*np.log10(max(1.,np.mean(np.sort(levels)[-5:])))])
    parts=segment_matches(raw,speech,matches)
    if offsets_only:
        return matches+parts
    if len(rows)<2:
        return {"phrases":len(rows)}
    corr,gain,noise=np.median(rows,axis=0)
    starts=sorted(starts+[stamp for stamp,_,_ in parts])
    return {"phrases":len(starts),"segmentMatches":len(parts),"correlation":round(corr,3),"voiceGainDb":round(gain,2),"keyboardDb":round(noise,2),
            "longestPhraseInterval":round(max(b-a for a,b in zip(starts,starts[1:])),2)}


def word_evidence(raw,word,expected,radius=RATE):
    # Look for separate voiced parts around a missing full-word match. Keep the
    # scores as evidence even when one syllable or the whole phrase is absent.
    span=RATE//8
    energy=np.r_[0.,np.cumsum(word*word)]
    if energy[-1]==0 or len(word)<span:
        return []
    rows=[]
    for fraction in (.15,.50,.85):
        center=int(np.searchsorted(energy,energy[-1]*fraction))
        offset=max(0,min(center-span//2,len(word)-span))
        piece=word[offset:offset+span]
        start=max(0,round(expected*RATE)+offset-radius)
        end=min(len(raw),round(expected*RATE)+offset+radius+span)
        sample=raw[start:end].astype(float)
        if len(sample)<span:
            continue
        power=np.r_[0.,np.cumsum(sample*sample)]
        norm=np.sqrt(np.maximum(1.,power[span:]-power[:-span])*max(1.,np.dot(piece,piece)))
        scores=np.abs(np.correlate(sample,piece,"valid"))/norm
        k=int(np.argmax(scores))
        rows.append({"score":round(float(scores[k]),3),"start":round((start+k-offset)/RATE,2)})
    return rows


def delayed_word_evidence(raw, word, stamp):
    # Отдельный диагноз для уже не прошедшего слова. Поиск ограничен одной фразой.
    parts = word_evidence(raw, word, stamp, RATE//2)
    result = {"parts": parts}
    if len(parts) == 3 and min(p["score"] for p in parts) >= .70:
        first, middle, last = (p["start"] for p in parts)
        if middle >= first-.04 and last >= middle-.04 and last-first > .12:
            result["lateTailMs"] = round((last-first)*1000)
    return result


def segment_matches(raw,speech,matches):
    # A single delayed Opus block can shift the second half of an intact word
    # relative to the first. Require all three voiced segments, independently
    # identified, at consistent positions between the correct neighbouring words.
    found=[]
    if len(speech)<3:
        return found
    ordered=sorted(matches)
    for (left,_,first),(right,_,last) in zip(ordered,ordered[1:]):
        missing=(first+1)%len(speech)
        if last!=(missing+1)%len(speech) or abs(right-left-2*PERIOD)>.9:
            continue
        parts=word_evidence(raw,speech[missing],(left+right)/2)
        if len(parts)==3 and min(p["score"] for p in parts)>=.70:
            stamps=[p["start"] for p in parts]
            if max(stamps)-min(stamps)<=.08:
                found.append((float(np.median(stamps)),min(p["score"] for p in parts),missing))
    return found


def speech_train(raw,speech,check_parts=False):
    # Overlapping windows cover the transition itself as well as each stable measurement.
    peaks=[]
    for start in range(0,len(raw),8*RATE):
        samples=raw[start:start+12*RATE]
        if len(samples)<min(map(len,speech)): break
        for offset,score,word_id in compare(samples.astype(float),speech,offsets_only=True):
            stamp=start/RATE+offset
            peak=(stamp,score,word_id)
            previous=next((i for i,p in enumerate(peaks) if abs(stamp-p[0])<=1),None)
            if previous is None:
                peaks.append(peak)
            elif score>peaks[previous][1]:
                peaks[previous]=peak
    peaks=sorted(peaks+segment_matches(raw,speech,peaks))
    if len(peaks)<2: return {"phrases":len(peaks)}
    seconds=len(raw)/RATE
    gaps=[]
    for a,b in zip(peaks,peaks[1:]):
        word=(a[2]+1)%len(speech)
        if b[2]!=word and b[0]-a[0]>=6:
            expected=(a[0]+b[0])/2
            gaps.append({"word":word,"expectedSeconds":round(expected,2),
                         "parts":word_evidence(raw,speech[word],expected)})
    detail={}
    if check_parts:
        incomplete=[]
        complete=interior=complete_interior=0
        for stamp,_,word in peaks:
            parts=word_evidence(raw,speech[word],stamp,RATE//8)
            starts=[part["start"] for part in parts]
            matched=len(parts)==3 and min(p["score"] for p in parts)>=.55 and max(starts)-min(starts)<=.12
            complete+=int(matched)
            if .125<=stamp and stamp+len(speech[word])/RATE+.125<=seconds:
                interior+=1
                complete_interior+=int(matched)
                if not matched:
                    incomplete.append({"seconds":round(stamp,2),"word":word,
                                       **delayed_word_evidence(raw,speech[word],stamp)})
        detail.update(threePartMatches=complete,interiorPhrases=interior,completeInterior=complete_interior,incomplete=incomplete)
    return {**detail,"seconds":round(seconds,2),"phrases":len(peaks),
            "longestPhraseInterval":round(max(b[0]-a[0] for a,b in zip(peaks,peaks[1:])),2),
            "unmatchedStartSeconds":round(peaks[0][0],2),"unmatchedEndSeconds":round(seconds-peaks[-1][0],2),
            "sequenceBreaks":sum((a[2]+1)%len(speech)!=b[2] for a,b in zip(peaks,peaks[1:])),
            "phraseSequence":[p[2] for p in peaks],
            "phraseSeconds":[round(p[0],2) for p in peaks],
            "unmatchedWords":gaps,
            "minimumCorrelation":round(min(score for _,score,_ in peaks),3)}


def edge_evidence(raw, words, train):
    """Diagnose incomplete boundary words; these partial matches never count as a pass."""
    if not train.get("phraseSeconds"):
        return []
    result = []
    end = len(raw)/RATE
    for direction, index in ((-1, 0), (1, -1)):
        origin = train["phraseSeconds"][index]
        word = train["phraseSequence"][index]
        for n in range(1, 1 + int(end/PERIOD)):
            when = origin + direction*n*PERIOD
            target = (word+direction*n) % len(words)
            if when < 0 or when+len(words[target])/RATE > end:
                break
            parts = word_evidence(raw,words[target],when)
            area = raw[max(0,round((when-.3)*RATE)):min(len(raw),round((when+.3)*RATE)+len(words[target]))].astype(float)
            result.append({"expectedSeconds":round(when,2),"word":target,"parts":parts,
                           "peak":round(float(np.max(np.abs(area))),1)})
    return result


def voice_socket():
    """Only numeric transport counters from the call socket marked by this test profile."""
    import re
    location = os.environ.get("ALTNET_AIR_DIAGNOSTICS")
    if not location:
        return {}
    try:
        owned = {f.name for f in Path(location).iterdir() if f.name.isdecimal()}
        if not owned:
            return {}
        rows = subprocess.check_output(
            ["ss", "-H", "-n", "-t", "-i", "-e", "state", "established"],
            text=True, timeout=1, stderr=subprocess.DEVNULL,
        ).splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    for i,line in enumerate(rows):
        inode = re.search(r"\bino:(\d+)",line)
        if not inode or inode[1] not in owned or i+1 >= len(rows):
            continue
        parts = line.split()
        info = rows[i+1].strip()
        match = re.search(r"\brtt:([.0-9]+)/",info)
        counters = {name:int(value) for name,value in re.findall(
            r"\b(bytes_received|bytes_sent|bytes_acked|bytes_retrans|notsent):(\d+)",info)}
        return {"recvQueue":int(parts[0]),"sendQueue":int(parts[1]),"tcpRttMs":float(match[1]) if match else None,**counters}
    return {}


class Probe:
    def __init__(self,name,root,stack,ui,media):
        self.name,self.root,self.ui,self.media,self.stack=name,root,ui,media,stack
        import runpy
        self.word_tools = runpy.run_path(str(Path(__file__).with_name("air-word-timeline.py")))
        self.word_dir = self.word_tools["fixture_dir"]()
        self.word_timer = None
        self.other="node2" if name=="node1" else "node1"
        self.processes=[]
        self.frames=set()
        self.reference=clip(self.other,RATE)
        self.local_reference=clip(self.name,RATE)

    def stop(self):
        for proc in self.processes:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
        self.processes.clear()

    def do(self,op,cmd):
        panel=self.ui.b.panel
        if op=="av_audio_progress":
            return {"micBytes":self.input_monitor.stat().st_size-self.input_offset,
                    "speakerBytes":self.output.stat().st_size-self.sweep_offset,
                    "voiceTcp":voice_socket()}
        if op=="av_enable_resume":
            selector='.air-media-tools input[type=checkbox]'
            assert panel("return win.document.querySelector(args[0])?.checked === false",selector)
            self.media["tap"](self.ui.b,selector)
            return panel("return win.document.querySelector(args[0])?.checked === true",selector)
        if op=="av_paused":
            waiting=panel("""return win.document.querySelector('.air-media-tools button')?.innerText.includes('Отменить восстановление')""")
            if not waiting:
                return False
            for path in Path('/proc').glob('[0-9]*/cmdline'):
                try:
                    argv=path.read_bytes().split(b'\0')
                except (OSError,PermissionError):
                    continue
                if b'video4linux2' in argv and b'/dev/video43' in argv:
                    return False
            return True
        if op=="av_camera_active":
            return panel("""return win.document.querySelector('.air-media-tools button')?.getAttribute('aria-pressed')==='true';""")
        if op=="av_reset_frames":
            self.frames.clear()
            return True
        if op=="av_camera":
            self.ui.dismiss_tips()
            self.media["tap"](self.ui.b,".air-media-tools button","Включить камеру" if cmd["on"] else "Выключить камеру")
            return True
        if op=="av_frame":
            data=panel("""const im=[...win.document.querySelectorAll('figure img')].find(el=>el.alt===args[0]);
                return im && im.getClientRects().length && im.complete && [160,320,640].includes(im.naturalWidth) && im.naturalHeight*16===im.naturalWidth*9 ?
                  im.currentSrc.split(',')[1] : null;""","Камера Эфир "+("Стриж" if self.name=="node1" else "Маяк"))
            if not data: return {"distinct":0}
            jpg=base64.b64decode(data,validate=True)
            with Image.open(io.BytesIO(jpg)) as im:
                size=im.size
                r,g,b = im.convert("RGB").getpixel((20,20))
            correct=b>r+90 and b>g+90 if self.name=="node1" else r>b+90 and r>g+90
            if correct:
                self.frames.add(hashlib.sha256(jpg).digest())
            return {"distinct":len(self.frames),"markerOK":correct,"size":size}
        if op=="av_window":
            value=panel("""return JSON.parse(win.document.documentElement.getAttribute('data-qa-video-window')||'null');""")
            if value:
                sample=value.pop("sample",None)
                value["markerOK"]=False
                if sample:
                    with Image.open(io.BytesIO(base64.b64decode(sample,validate=True))) as frame:
                        r,g,b=frame.convert("RGB").getpixel((18,18))
                    value["markerOK"]=b>max(r,g)+90 if self.name=="node1" else r>max(b,g)+90
            return value
        if op=="av_link_stats":
            readings=[]
            for file in (self.root/"active-media").glob("videoQ.*-*"):
                key,stamp=file.name.rsplit("-",1)
                values=key.split(".")[1:]
                if stamp.isdecimal() and len(values)==5 and all(v.isdecimal() for v in values):
                    readings.append((int(stamp),list(map(int,values))))
            return [values for _,values in sorted(readings)[-3:]]
        if op=="av_start_window":
            return panel("""const [name,length]=args, widths={}, doc=win.document;
                const start=win.performance.now(), seen=new Set(), buckets=[];
                const canvas=doc.createElement('canvas');
                canvas.width=64; canvas.height=36;
                const ctx=canvas.getContext('2d',{willReadFrequently:true});
                doc.documentElement.removeAttribute('data-qa-video-window');
                let previous=null, count=0, last=start, gap=0;
                function paint() {
                    const now=win.performance.now();
                    if(now-start>=length){
                        doc.documentElement.setAttribute('data-qa-video-window',JSON.stringify({
                          widths,frames:count,sample:previous?.split(',')[1],fps:Math.round(count*1e4/(now-start))/10,
                          framesPerSecond:buckets,maxFrameGapMs:Math.round(Math.max(gap,now-last)),seconds:(now-start)/1000}));
                        return;
                    }
                    const im=[...doc.querySelectorAll('figure img')].find(el=>el.alt===name);
                    if(im && im.complete && im.naturalWidth && im.getClientRects().length && im.currentSrc!==previous){
                        previous=im.currentSrc;
                        ctx.drawImage(im,0,0,64,36);
                        const pixels=ctx.getImageData(0,0,64,36).data;
                        let hash=2166136261;
                        for(let i=0;i<pixels.length;i+=4) hash=Math.imul(hash^pixels[i],16777619);
                        if(!seen.has(hash)){
                            seen.add(hash);
                            gap=Math.max(gap,now-last); last=now; count++;
                            const slot=Math.floor((now-start)/1000);
                            buckets[slot]=(buckets[slot]||0)+1;
                            widths[im.naturalWidth]=(widths[im.naturalWidth]||0)+1;
                        }
                    }
                    win.requestAnimationFrame(paint);
                }
                win.requestAnimationFrame(paint);
                return true;
                ""","Камера Эфир "+("Стриж" if self.name=="node1" else "Маяк"),cmd.get("seconds",30)*1000)
        if op=="av_begin":
            preset=cmd["preset"]
            assert preset in ("off","strong")
            selector='.air-media-tools select:has(option[value="off"])'
            self.ui.dismiss_tips()
            def selected():
                return panel("""const el=win.document.querySelector(args[0]);
                   const saved=JSON.parse(win.localStorage.getItem('altnet.rtc.audio.v1.fast')||'{}');
                   return el?.value===args[1] && saved.preset===args[1];""",selector,preset)
            for attempt in range(3):
                if selected():
                    break
                self.ui.b.script(self.media["workspace"]["WINDOW"]+"w.focus();b.focus();")
                focused=panel("""const el=win.document.querySelector(args[0]);
                    if(!el || el.disabled || !el.getClientRects().length) return false;
                    el.scrollIntoView({block:'center'}); el.focus();
                    return win.document.activeElement===el;""",selector)
                if focused:
                    # Use the closed native select. Opening its X11 popup races
                    # with Gecko assigning keyboard focus to the popup window.
                    keys=["End","Up" if preset=="strong" else "Home"]
                    subprocess.run(["xdotool","key","--clearmodifiers","--delay","120",*keys],check=True)
                for _ in range(12):
                    if selected(): break
                    time.sleep(.12)
            assert selected(),"Native noise preset and profile did not agree"
            self.stop()
            if cmd.get("speechOnly") is True:
                wave=np.zeros(48000*PERIOD)
            else:
                noise=pcm(Path(__file__).with_name("qa-typing.wav"),48000,PERIOD)
                assert len(noise)==48000*PERIOD
                # Rotate recording to put active typing before the spoken phrase.
                noise=np.roll(noise, -int(np.argmax(np.convolve((noise.reshape(-1,480)**2).mean(axis=1),np.ones(35),'same'))*480)+48000)
                wave=noise * (850/max(1,np.sqrt(np.mean(noise**2))))
            words=clip(self.name,48000)
            source=self.root/"av-input.pcm"
            # Different spoken words make missed or repeated phrases identifiable
            # even when the codec or resampler changes the waveform phase.
            # Семь циклов длиннее окна измерения. Разная громкость отличает
            # два произнесения одного слова по пакетам без изменения протокола.
            with source.open("wb") as target:
                for gain in (.74,.94,.80,1.,.86,.97,.90):
                    for word in words:
                        samples=wave.copy()
                        samples[72000:72000+len(word)]+=gain*word
                        target.write(np.clip(samples,-32768,32767).astype("<i2").tobytes())
            self.preset=preset
            # The network can take minutes to recover. Keep the three-word source
            # playing until the preset changes or the call ends, at constant disk cost.
            play=self.media["child"](self.stack,["pacat","--raw","--device=mic","--rate=48000","--channels=1","--format=s16le"],stdin=subprocess.PIPE)
            self.processes.append(play)
            try:
                loop=self.media["child"](self.stack,["ffmpeg","-nostdin","-loglevel","error","-stream_loop","-1",
                    "-f","s16le","-ar","48000","-ac","1","-i",str(source),"-c:a","copy","-f","s16le","pipe:1"],stdout=play.stdin)
                self.processes.insert(0,loop)
            finally:
                play.stdin.close()
            return True
        if op=="av_listen":
            self.offset=0
            self.output=self.root/("av-received-"+self.preset+".pcm")
            with self.output.open("wb") as out:
                self.processes.append(self.media["child"](self.stack,["parec","--raw","--device=speakers.monitor","--rate=16000","--channels=1","--format=s16le"],stdout=out))
            self.second_monitor=self.root/"av-second-speaker.pcm"
            with self.second_monitor.open("wb") as out:
                self.processes.append(self.media["child"](self.stack,["parec","--raw","--device=speakers.monitor",
                    "--rate=16000","--channels=1","--format=s16le","--latency-msec=20"],stdout=out))
            self.input_monitor=self.root/("av-test-microphone-"+self.preset+".pcm")
            with self.input_monitor.open("wb") as out:
                self.processes.append(self.media["child"](self.stack,["parec","--raw","--device=mic.monitor","--rate=16000","--channels=1","--format=s16le"],stdout=out))
            self.since=time.monotonic()
            self.next_noise_scan=self.since+60
            return True
        if op=="av_new_audio":
            self.since=time.monotonic()
            self.offset=self.output.stat().st_size//2*2
            self.mic_offset=self.input_monitor.stat().st_size//2*2
            return True
        if op=="av_mark_sweep":
            import sys
            if self.word_timer is None:
                self.word_timer = self.media["child"](self.stack,[sys.executable,"-IB",str(Path(__file__).with_name("air-word-timeline.py")),"--timer",str(self.word_dir)])
            self.word_start = self.word_tools["offsets"](self.word_dir)
            self.word_epoch = time.monotonic_ns()
            self.second_start = self.second_monitor.stat().st_size//2*2
            self.sweep_offset=self.output.stat().st_size//2*2
            self.input_offset=self.input_monitor.stat().st_size//2*2
            return True
        if op=="av_mark_window_speech":
            self.window_offset=self.output.stat().st_size//2*2
            return True
        if op=="av_window_speech":
            raw=np.memmap(self.output,dtype="<i2",mode="r",offset=self.window_offset)
            return speech_train(raw,self.reference)
        if op=="av_sweep_speech":
            word_end = self.word_tools["offsets"](self.word_dir)
            raw=np.memmap(self.output,dtype="<i2",mode="r",offset=self.sweep_offset)
            microphone=np.memmap(self.input_monitor,dtype="<i2",mode="r",offset=self.input_offset)
            result=speech_train(raw,self.reference,cmd.get("checkParts") is True)
            result["localMicrophone"]=speech_train(microphone,self.local_reference,cmd.get("checkParts") is True)
            result["timeline"] = self.word_tools["analyze"](self.word_dir, self.word_start, word_end, self.word_epoch,
                                                        self.local_reference, self.reference, result, word_evidence)
            second=np.memmap(self.second_monitor,dtype="<i2",mode="r",offset=self.second_start)
            result["timeline"]["secondMonitor"]=[
                {"word":word,"primarySeconds":stamp,"parts":word_evidence(second,self.reference[word],stamp,RATE)}
                for stamp,word in zip(result.get("phraseSeconds",[]),result.get("phraseSequence",[]))]
            result["timeline"]["originNs"]=self.word_epoch
            result["timeline"]["monitorOffset"]=self.sweep_offset
            events = sorted((tuple(map(int, p.name.split("-")[1:])) for p in self.word_dir.glob("playout-*-*-*-*-*")), key=lambda e:e[-1])
            result["timeline"]["outputReserves"] = [{"process":pid, "stream":index, "targetMs":target, "actualMs":actual,
                "relativeMs":round((ts-self.word_epoch)/1e6)} for pid,index,target,actual,ts in events]
            if cmd.get("traceEdges"):
                result["edgeEvidence"]=edge_evidence(raw,self.reference,result)
                result["localMicrophone"]["edgeEvidence"]=edge_evidence(microphone,self.local_reference,result["localMicrophone"])
            return result
        if op in ("av_measure","av_noise_measure","av_recovery_measure"):
            if time.monotonic()-self.since<14:return {"phrases":0}
            if op=="av_noise_measure":
                if time.monotonic()<self.next_noise_scan:
                    return {"phrases":0}
                self.next_noise_scan=time.monotonic()+4
            window=75 if op=="av_noise_measure" else 45
            raw=np.fromfile(self.output,dtype="<i2",offset=self.offset)[-RATE*window:].astype(float)
            reference=self.reference[:1] if op=="av_noise_measure" else self.reference
            result=compare(raw,reference) if len(raw)>RATE*9 else {"phrases":0}
            if op=="av_recovery_measure":
                local=np.fromfile(self.input_monitor,dtype="<i2",offset=self.mic_offset)[-RATE*45:].astype(float)
                result["inputPhrases"]=compare(local,self.local_reference)["phrases"] if len(local)>RATE*9 else 0
            if op=="av_noise_measure" and result.get("phrases",0)>=5:
                local=np.fromfile(self.input_monitor,dtype="<i2")[-RATE*window:].astype(float)
                result["localInput"]=compare(local,self.local_reference[:1])
            return result
        if op=="av_stop":
            self.stop()
            return True
        raise ValueError(op)
