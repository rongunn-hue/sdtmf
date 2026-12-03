import numpy as np
import sdtmf05 as S, sim2, sim3, fm
FS=S.FS
# 1. pre/de-emphasis round trip, no noise, no limiter, wide band
rng=np.random.default_rng(1)
x=np.concatenate([np.zeros(500),S.modulate(S.frame_symbols(sim2.TXT),300),np.zeros(500)])
cfg=dict(pre=True,clip=None,noise='fm',band=(100,5000))
y=fm.channel(x,rng,300.0,cfg)          # SNR 300 dB = no noise
print('round trip max abs error (band 100-5000, no noise):', float(np.max(np.abs(y-x))), ' signal rms', float(np.sqrt(np.mean(x**2))))
# 2. filter attenuation at the eight tones
fr=np.array([450,750,1050,1350,1650,1950,2250,2550.])
print('tone   Hz: '+' '.join('%6d'%f for f in fr))
for b in ((300,3000),(400,2700),(500,2500)):
    a=20*np.log10(fm.bpf(fr,*b))
    print('BPF %d-%d dB: '%b+' '.join('%6.2f'%v for v in a))
print('pre-emphasis gain dB (1 kHz ref): '+' '.join('%6.1f'%(20*np.log10(f/1000)) for f in fr))
# 3. noiseless frame success per config and mode, and crest factors
for cn,c in fm.CONFIGS.items():
    row=[]
    for m in ('sdtmf300','bell202','orthafsk'):
        n=20;ok=sum(fm.trial((m,300.0,i,c)) for i in range(n))
        row.append('%s %d/%d'%(m,ok,n))
    print('%-22s noiseless: '%cn+'  '.join(row))
for name,sig in (('SDTMF-300 audio',S.modulate(S.frame_symbols(sim2.TXT),300)),('Bell202 audio',sim3.make_afsk(1200,2200)[0](sim2.TXBITS))):
    print('%-16s crest factor (peak/rms) %.2f'%(name,np.max(np.abs(sig))/np.sqrt(np.mean(sig**2))))
