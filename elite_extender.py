import ctypes as C
from ctypes import wintypes as W
import json, os, pathlib, tkinter as tk, xml.etree.ElementTree as ET
from tkinter import ttk, filedialog, messagebox
import pygame

ROOT=pathlib.Path(os.environ.get('LOCALAPPDATA',str(pathlib.Path.home())))
CONFIG=ROOT/'EliteBindingExtender'/'mappings.json'
BINDIR=ROOT/'Frontier Developments'/'Elite Dangerous'/'Options'/'Bindings'
U=C.windll.user32; K=C.windll.kernel32
U.GetForegroundWindow.restype=W.HWND
K.OpenProcess.restype=W.HANDLE
K.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD]
K.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)]
K.CloseHandle.argtypes=[W.HANDLE]
KEYS={**{chr(i):i for i in range(65,91)},**{str(i):48+i for i in range(10)},**{f'F{i}':111+i for i in range(1,25)},'Space':32,'Tab':9,'Escape':27,'Return':13,'Backspace':8,'Insert':45,'Delete':46,'Home':36,'End':35,'PageUp':33,'PageDown':34,'LeftArrow':37,'UpArrow':38,'RightArrow':39,'DownArrow':40,'LeftShift':160,'RightShift':161,'LeftControl':162,'RightControl':163,'LeftAlt':164,'RightAlt':165,'Comma':188,'Period':190,'Slash':191,'Semicolon':186,'Apostrophe':222,'Minus':189,'Equals':187,'LeftBracket':219,'RightBracket':221,'Backslash':220,'Grave':192,**{f'Numpad_{i}':96+i for i in range(10)}}
# Scan-code injection; extended keys need E0 flag.
EXT={33,34,35,36,37,38,39,40,45,46,163,165}
class KI(C.Structure):
    _fields_=[('wVk',W.WORD),('wScan',W.WORD),('dwFlags',W.DWORD),('time',W.DWORD),('dwExtraInfo',C.c_size_t)]
class MI(C.Structure):
    _fields_=[('dx',W.LONG),('dy',W.LONG),('mouseData',W.DWORD),('dwFlags',W.DWORD),('time',W.DWORD),('dwExtraInfo',C.c_size_t)]
class HI(C.Structure):
    _fields_=[('uMsg',W.DWORD),('wParamL',W.WORD),('wParamH',W.WORD)]
class IU(C.Union):
    _fields_=[('ki',KI),('mi',MI),('hi',HI)]
class INPUT(C.Structure):
    _fields_=[('type',W.DWORD),('u',IU)]
U.SendInput.argtypes=[W.UINT,C.POINTER(INPUT),C.c_int]
U.SendInput.restype=W.UINT

def send(v,down):
    scan=U.MapVirtualKeyW(v,0)
    if not scan: return False
    obj=INPUT(1,IU(ki=KI(0,scan,8|(1 if v in EXT else 0)|(0 if down else 2),0,0)))
    return U.SendInput(1,C.byref(obj),C.sizeof(obj))==1

def foreground():
    pid=W.DWORD(); U.GetWindowThreadProcessId(U.GetForegroundWindow(),C.byref(pid))
    h=K.OpenProcess(0x1000,False,pid.value)
    if not h:return False
    try:
        b=C.create_unicode_buffer(32768); n=W.DWORD(len(b))
        return bool(K.QueryFullProcessImageNameW(h,0,b,C.byref(n))) and pathlib.Path(b.value).name.lower() in ('elitedangerous64.exe','elitedangerous.exe')
    finally: K.CloseHandle(h)

def chord(e):
    if e is None or e.get('Device')!='Keyboard':return None
    parts=list(e.findall('Modifier'))+[e]; out=[]
    for p in parts:
        if p.get('Device')!='Keyboard':return None
        v=KEYS.get(p.get('Key','').removeprefix('Key_'))
        if v is None:return None
        if v not in out:out.append(v)
    return out or None

def desc(e):
    if e is None or not e.get('Key'):return '—'
    return ' + '.join(f"{x.get('Device','?')}: {x.get('Key','?')}" for x in list(e.findall('Modifier'))+[e])

class App:
    def __init__(self,root):
        self.root=root; root.title('Elite Binding Extender');root.geometry('1150x690')
        pygame.init();pygame.joystick.init();self.joys={};self.refresh_devices()
        self.rows={};self.maps={};self.path=None;self.capture=None;self.prev=set();self.active={};self.held={};self.enabled=tk.BooleanVar(value=False);self.was_focus=False
        self.status=tk.StringVar(value='Open your active .binds file to begin.');self.filter=tk.StringVar();self.filter.trace_add('write',lambda *_:self.populate())
        bar=ttk.Frame(root,padding=10);bar.pack(fill='x')
        for label,cmd in [('Open bindings',self.open),('Assign third input',self.assign),('Remove third input',self.remove),('Refresh controllers',self.reconnect),('Save mappings',self.save)]:ttk.Button(bar,text=label,command=cmd).pack(side='left',padx=3)
        ttk.Checkbutton(bar,text='Enable remapping',variable=self.enabled,command=self.release).pack(side='right')
        ttk.Label(root,text='Third input → existing keyboard binding | Game must be foreground | No game file changes',padding=10).pack(anchor='w')
        search=ttk.Frame(root,padding=6);search.pack(fill='x');ttk.Label(search,text='Filter commands:').pack(side='left');ttk.Entry(search,textvariable=self.filter).pack(side='left',fill='x',expand=True)
        area=ttk.Frame(root);area.pack(fill='both',expand=True,padx=10)
        self.tree=ttk.Treeview(area,columns=('command','primary','secondary','third','target'),show='headings',selectmode='browse')
        for c,l,w in [('command','Command',230),('primary','Primary',220),('secondary','Secondary',220),('third','Third input',220),('target','Keyboard output',180)]:self.tree.heading(c,text=l);self.tree.column(c,width=w)
        sb=ttk.Scrollbar(area,orient='vertical',command=self.tree.yview);self.tree.configure(yscrollcommand=sb.set);sb.pack(side='right',fill='y');self.tree.pack(fill='both',expand=True)
        ttk.Label(root,textvariable=self.status,wraplength=1100,padding=10).pack(fill='x');root.protocol('WM_DELETE_WINDOW',self.close);root.after(20,self.poll)
        if CONFIG.exists():
            try:
                d=json.loads(CONFIG.read_text());p=pathlib.Path(d['file']);
                if p.exists():self.load(p);self.maps={k:v for k,v in d['mappings'].items() if k in self.rows and self.rows[k][2]};self.populate()
            except Exception as e:self.status.set(f'Configuration not loaded: {e}')
    def refresh_devices(self):
        self.joys={}
        for i in range(pygame.joystick.get_count()):
            j=pygame.joystick.Joystick(i);j.init();self.joys[j.get_instance_id()]=j
    def reconnect(self):
        self.release();self.refresh_devices();self.status.set(f'{len(self.joys)} controllers detected. Identical devices may share a GUID.')
    def open(self):
        p=filedialog.askopenfilename(initialdir=str(BINDIR if BINDIR.exists() else ROOT),filetypes=[('Elite bindings','*.binds'),('XML','*.xml')]);
        if p:
            try:self.load(pathlib.Path(p))
            except Exception as e:messagebox.showerror('Import failed',str(e))
    def load(self,p):
        rows={}
        for e in ET.parse(p).getroot():
            a=e.find('Primary');b=e.find('Secondary')
            if a is not None or b is not None:rows[e.tag]=(desc(a),desc(b),chord(a) or chord(b))
        if not rows:raise ValueError('No Primary/Secondary commands found.')
        self.release();self.enabled.set(False);self.path=p;self.rows=rows;self.maps={};self.populate();self.status.set(f'Imported {len(rows)} commands from {p.name}. Select a command with keyboard output.')
    def populate(self):
        self.tree.delete(*self.tree.get_children());f=self.filter.get().lower()
        for k,(a,b,t) in self.rows.items():
            if f not in k.lower():continue
            m=self.maps.get(k,'—');target=' + '.join(next((n for n,v in KEYS.items() if v==x),str(x)) for x in t) if t else 'Unsupported'
            self.tree.insert('', 'end',iid=k,values=(k,a,b,m,target))
    def selected(self):
        s=self.tree.selection();return s[0] if s else None
    def assign(self):
        k=self.selected()
        if not k:return
        if not self.rows[k][2]:messagebox.showinfo('Unsupported','This command needs an existing supported keyboard binding in Elite Dangerous.');return
        self.enabled.set(False);self.release();self.capture=k;self.status.set('Press a controller button or keyboard key (F13–F24 recommended). Escape cancels. Release the mouse first.')
    def remove(self):
        self.release();self.maps.pop(self.selected(),None);self.populate()
    def save(self):
        if not self.path:return
        CONFIG.parent.mkdir(parents=True,exist_ok=True);CONFIG.write_text(json.dumps({'file':str(self.path),'mappings':self.maps},indent=2));self.status.set(f'Saved to {CONFIG}')
    def inputs(self):
        pygame.event.pump();s={f'key:{v}' for v in set(KEYS.values()) if U.GetAsyncKeyState(v)&0x8000}
        for j in self.joys.values():
            try:
                for b in range(j.get_numbuttons()):
                    if j.get_button(b):s.add(f'joy:{j.get_guid()}:{b+1}')
            except pygame.error:pass
        return s
    def release(self):
        for v in reversed(list(self.held)):send(v,False)
        self.held.clear();self.active.clear();self.was_focus=False
    def poll(self):
        try:
            s=self.inputs();new=s-self.prev
            if self.capture and new:
                k=self.capture;self.capture=None
                if 'key:27' in new:self.status.set('Assignment cancelled.')
                else:
                    m=sorted(new)[0];v=int(m.split(':')[1]) if m.startswith('key:') else None
                    targets={x for q in self.rows.values() for x in (q[2] or [])}
                    if m in (val for key,val in self.maps.items() if key!=k) or (v is not None and v in targets):self.status.set('Rejected: duplicate input or keyboard output collision. Try an unused key/controller button.')
                    else:self.maps[k]=m;self.populate();self.status.set(f'Assigned {m} to {k}. Save and enable when ready.')
            focus=self.enabled.get() and foreground() and not self.capture
            if not focus:
                if self.active:self.release()
            elif self.was_focus:
                for k,m in self.maps.items():
                    if k in self.active and m not in s:
                        for v in reversed(self.active.pop(k)):
                            self.held[v]-=1
                            if self.held[v]==0:send(v,False);del self.held[v]
                    elif m in new and k not in self.active:
                        t=self.rows[k][2];self.active[k]=[]
                        for v in t:
                            if v not in self.held:
                                if not send(v,True):self.status.set('Windows rejected input injection. Remapping disabled.');self.enabled.set(False);self.release();break
                                self.held[v]=0
                            self.held[v]+=1;self.active[k].append(v)
            self.was_focus=bool(focus and self.enabled.get());self.prev=s
        except Exception as e:self.enabled.set(False);self.release();self.status.set(f'Remapping stopped: {e}')
        finally:self.root.after(20,self.poll)
    def close(self):self.release();pygame.quit();self.root.destroy()

if __name__=='__main__':App(tk.Tk()).root.mainloop()
