"""Boss-level proposals. Each may be sound or a trap; the department report is right 85% of the time."""
import random
from itertools import count

# title|proposal|cost|report if sound|report if not|yes+sound|yes+trap|no+sound   (lakh, reputation)
DECK = """Second MRI|Buy a second MRI scanner|30|Radiology turned away 14 scans a day|The current scanner is idle half the day|55,4|6,-2|-5,-3
Drug vendor|Move to a vendor quoting 30% less|0|Valid GMP certificate, three hospitals vouch for it|Two of its batches failed lab tests|12,0|-20,-12|-3,0
Nurses' raise|Grant nurses a raise|3|Nine nurses are ready to resign|Pay already matches rival hospitals|5,6|0,1|-8,-8
Insurance scheme|Join a low-tariff government scheme|5|Beds are empty and it pays within 30 days|It owes other hospitals for eight months|14,5|-4,-2|-4,-2
Surgical robot|Buy a surgical robot|45|Surgeons are trained and patients ask for it|No surgeon here is trained on it|80,6|5,-4|-4,-2
Health camp|Fund a village health camp|4|Referrals from that district have fallen|The organiser wants election publicity|7,6|0,-6|0,-3
Lab outsourcing|Give the lab to a private chain|2|Accredited, with half our turnaround time|It lost accreditation at two sites|15,2|-10,-9|-4,0
Generator|Buy a backup generator|12|Three power cuts hit theatres|The current backup passed its load test|22,3|2,0|-18,-10
Film shoot|Rent out a wing to a film crew|0|The wing is closed and has its own entrance|They want the corridor beside the ICU|8,1|2,-12|-2,0
Star surgeon|Hire a famous cardiac surgeon|24|Strong references and referrals are rising|Two hospitals have complaints pending against him|45,8|-8,-14|-3,-2
Records system|Replace the records software|10|The old system crashed six times|No hospital runs this version yet|17,3|-6,-8|-6,-4
Medicine discount|Give walk-ins 15% off medicines|2|A new chemist next door is taking customers|Pharmacy margin is already near zero|6,4|-5,1|-4,-3
Oxygen tank|Install a bulk oxygen tank|18|Cylinder costs doubled and stock ran out|Oxygen use has fallen for three months|30,4|4,0|-8,-6
Overseas agent|Sign a medical tourism agent|6|Listed hospitals confirm paying patients|Wants a large advance, gives no references|18,4|-6,-7|-3,0
Solar roof|Install rooftop solar panels|14|Power bills rose and the roof passed survey|The roof needs repair first|22,2|-5,-1|-3,0
Drug trial|Host a paid drug trial|1|Ethics committee approved the consent forms|The sponsor wants consent forms shortened|12,2|-15,-18|0,-1
Ambulances|Add two ambulances|9|Emergency patients are reaching rivals first|Current ambulances make three trips a day|16,6|1,0|-5,-5
Used ventilators|Buy refurbished ventilators cheaply|7|Certified refurbisher, two-year warranty|No service record or warranty|14,3|-12,-15|-5,-3
Infection training|Pay for infection-control training|2|Post-surgery infections are rising|Staff finished the same course recently|6,6|0,0|-5,-7
Big donation|Accept a large donation|0|The donor asks only for a name plaque|The donor expects his contacts to jump the ER queue|15,3|15,-18|-6,0"""


class Board:
    def __init__(self, kernel, finance, seed):
        self.k, self.money, self.rng = kernel, finance, random.Random(seed + 3000)
        self.open, self.results, self.ticket, self.deck = {}, [], count(1), []
        self.right = self.total = 0
        for _ in range(3):
            self.propose()
        kernel.at(120, self.tick)

    def tick(self):
        if len(self.open) < 5:
            self.propose()
        self.k.after(120, self.tick)

    def propose(self):
        if not self.deck:
            self.deck = self.rng.sample(DECK.split("\n"), len(DECK.split("\n")))
        title, ask, cost, good, bad, *outcomes = self.deck.pop().split("|")
        sound = self.rng.random() < 0.5
        says_sound = sound if self.rng.random() < 0.85 else not sound
        scale = self.rng.uniform(0.8, 1.2)
        self.open[next(self.ticket)] = {
            "title": title, "ask": ask, "cost": round(float(cost) * scale * 100000),
            "report": good if says_sound else bad, "sound": sound, "scale": scale,
            "outcomes": [[float(x) for x in o.split(",")] for o in outcomes]}

    def decide(self, number, yes):
        card = self.open.pop(number)
        if yes and card["cost"]:
            self.money.pay(f"board: {card['title']}", card["cost"] * 100, "Investments", "Capex")
        win, trap, miss = card["outcomes"]
        lakh, rep = (win if card["sound"] else trap) if yes else (miss if card["sound"] else (0, 1))
        self.k.after(1440, self.settle, card, yes, round(lakh * card["scale"] * 100000), rep)

    def settle(self, card, yes, rupees, rep):
        if rupees > 0:
            self.money.collect(f"board: {card['title']}", rupees * 100, "BoardIncome")
        elif rupees < 0:
            self.money.pay(f"board: {card['title']}", -rupees * 100, "Penalties", "Operating")
        self.money.rate(rep)
        right = yes == card["sound"]
        self.right, self.total = self.right + right, self.total + 1
        net = rupees - (card["cost"] if yes else 0)
        self.results = [[card["title"], "approved" if yes else "rejected", right, net, rep]] + self.results[:7]
