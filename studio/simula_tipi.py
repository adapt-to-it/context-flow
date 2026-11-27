"""Tipi e costanti del simulatore delle politiche di fold (studio/simula.py)."""
from dataclasses import dataclass, field

PESO_SCRITTURA = 2.0                       # scrittura in cache a 1 ora, in token di ingresso
PESO_LETTURA = {"claude-fable": 0.025}     # per prefisso del modello; gli altri modelli PESO_LETTURA_BASE
PESO_LETTURA_BASE = 0.05
SOGLIA = 360_000                           # contesto oltre il quale Claude Code compatta
INF = float("inf")


@dataclass(frozen=True)
class Politica:
    coda: int                # token recenti che il fold non tocca
    alta: float = INF        # a caldo si avanza quando il contesto simulato arriva qui; INF = mai
    freddo: float = 3600     # secondi di pausa oltre i quali avanzare non costa cache; INF = mai
    provoca: bool = False    # provoca un create (404) se un continue supera `alta`
    guadagno: float = 0      # a caldo (anche provocato) si avanza solo se libera almeno questi token


@dataclass
class Esito:
    richieste: int = 0                 # richieste al modello considerate (stato 200, con usage)
    collegate: int = 0                 # continue ricollegati al padre
    non_collegate: int = 0             # continue senza padre: passano invariati
    letti_reali: float = 0
    scritti_reali: float = 0
    letti_sim: float = 0
    scritti_sim: float = 0
    peso_reale: float = 0              # letti per il peso di lettura del modello più scritti per PESO_SCRITTURA
    peso_sim: float = 0
    avanzamenti_freddo: int = 0
    avanzamenti_caldo: int = 0
    provocati: int = 0
    picchi_reali: list = field(default_factory=list)   # una voce per conversazione: contesto massimo reale
    picchi_sim: list = field(default_factory=list)     # stessa posizione: contesto massimo simulato
    per_richiesta: list = field(default_factory=list)  # (ctx reale, ctx sim, letti sim, scritti sim), una per richiesta
