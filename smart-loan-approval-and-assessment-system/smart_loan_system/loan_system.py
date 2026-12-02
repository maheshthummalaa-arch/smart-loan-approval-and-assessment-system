"""
Smart Loan Approval and Assessment System
-----------------------------------------
A simple rule-based loan assessment engine with:
  * EMI calculation
  * Debt-to-income (DTI) analysis
  * Weighted risk scoring (0-100)
  * Automatic decision: APPROVED / MANUAL REVIEW / REJECTED
  * Risk-based interest rate
  * SQLite storage of every application

Run:
    python loan_system.py            # interactive mode
    python loan_system.py --demo     # run sample applicants
    python loan_system.py --history  # show saved applications
"""

import sqlite3
import sys
from dataclasses import dataclass, asdict
from datetime import datetime

DB_FILE = "loans.db"

# ----------------------------- Configuration ------------------------------
MIN_AGE, MAX_AGE = 21, 60
MAX_DTI = 0.50                 # total EMIs may not exceed 50% of income
APPROVE_THRESHOLD = 70         # score >= 70  -> approved
REVIEW_THRESHOLD = 50          # 50 <= score < 70 -> manual review
BASE_RATE = 8.5                # annual interest rate (%) for best applicants

PURPOSE_RISK = {               # lower = safer
    "home": 0.0,
    "education": 0.5,
    "vehicle": 1.0,
    "business": 2.0,
    "personal": 3.0,
}


# ------------------------------- Data model -------------------------------
@dataclass
class Applicant:
    name: str
    age: int
    monthly_income: float
    employment_years: float
    credit_score: int          # 300 - 900 (CIBIL-style)
    existing_emi: float        # monthly obligations already running
    loan_amount: float
    tenure_months: int
    purpose: str = "personal"


@dataclass
class Decision:
    status: str
    score: float
    interest_rate: float
    emi: float
    dti: float
    reasons: list


# ------------------------------ Core logic --------------------------------
def calculate_emi(principal: float, annual_rate: float, months: int) -> float:
    """Standard reducing-balance EMI formula."""
    r = annual_rate / 12 / 100
    if r == 0:
        return principal / months
    factor = (1 + r) ** months
    return principal * r * factor / (factor - 1)


def risk_score(a: Applicant, dti: float) -> float:
    """Weighted score out of 100. Higher is better."""
    # Credit score (40 pts): 300 -> 0, 900 -> 40
    credit = max(0, min(a.credit_score, 900) - 300) / 600 * 40

    # DTI (25 pts): 0% -> 25, 50%+ -> 0
    dti_pts = max(0.0, 1 - dti / MAX_DTI) * 25

    # Employment stability (15 pts): 10+ years -> full
    emp = min(a.employment_years, 10) / 10 * 15

    # Loan-to-annual-income (10 pts): <=1x full, >=6x zero
    lti = a.loan_amount / (a.monthly_income * 12)
    lti_pts = max(0.0, min(1.0, (6 - lti) / 5)) * 10

    # Age band (5 pts): best between 28 and 50
    age_pts = 5 if 28 <= a.age <= 50 else 3

    # Purpose (5 pts)
    purpose_pts = 5 - PURPOSE_RISK.get(a.purpose.lower(), 3.0) / 3 * 5 + 0
    purpose_pts = max(0.0, purpose_pts)

    return round(credit + dti_pts + emp + lti_pts + age_pts + purpose_pts, 2)


def interest_rate_for(score: float, purpose: str) -> float:
    """Better score -> lower rate."""
    spread = (100 - score) / 100 * 8          # 0 - 8 % extra
    return round(BASE_RATE + spread + PURPOSE_RISK.get(purpose.lower(), 3.0) * 0.25, 2)


def assess(a: Applicant) -> Decision:
    reasons = []

    # --- Hard rejection rules ---
    if not (MIN_AGE <= a.age <= MAX_AGE):
        reasons.append(f"Age {a.age} outside allowed range {MIN_AGE}-{MAX_AGE}")
    if a.monthly_income < 15000:
        reasons.append("Monthly income below minimum of 15,000")
    if a.credit_score < 550:
        reasons.append(f"Credit score {a.credit_score} below minimum of 550")
    if a.employment_years < 1:
        reasons.append("Less than 1 year of employment history")
    if a.loan_amount <= 0 or a.tenure_months <= 0:
        reasons.append("Invalid loan amount or tenure")

    if reasons:
        return Decision("REJECTED", 0, 0, 0, 0, reasons)

    # --- Provisional EMI to evaluate affordability ---
    provisional_rate = interest_rate_for(60, a.purpose)
    emi = calculate_emi(a.loan_amount, provisional_rate, a.tenure_months)
    dti = (a.existing_emi + emi) / a.monthly_income

    score = risk_score(a, dti)
    rate = interest_rate_for(score, a.purpose)
    emi = calculate_emi(a.loan_amount, rate, a.tenure_months)
    dti = (a.existing_emi + emi) / a.monthly_income

    if dti > MAX_DTI:
        reasons.append(f"Debt-to-income ratio {dti:.0%} exceeds limit of {MAX_DTI:.0%}")
        return Decision("REJECTED", score, rate, round(emi, 2), round(dti, 3), reasons)

    if score >= APPROVE_THRESHOLD:
        status = "APPROVED"
        reasons.append("Strong overall profile")
    elif score >= REVIEW_THRESHOLD:
        status = "MANUAL REVIEW"
        reasons.append("Borderline score - needs an officer's review")
    else:
        status = "REJECTED"
        reasons.append(f"Risk score {score} below minimum of {REVIEW_THRESHOLD}")

    return Decision(status, score, rate, round(emi, 2), round(dti, 3), reasons)


# ------------------------------- Database ---------------------------------
def init_db():
    with sqlite3.connect(DB_FILE) as con:
        con.execute(
            """CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created TEXT, name TEXT, age INTEGER, monthly_income REAL,
                credit_score INTEGER, loan_amount REAL, tenure_months INTEGER,
                purpose TEXT, status TEXT, score REAL, interest_rate REAL,
                emi REAL, dti REAL, reasons TEXT)"""
        )


def save(a: Applicant, d: Decision):
    with sqlite3.connect(DB_FILE) as con:
        con.execute(
            """INSERT INTO applications
               (created,name,age,monthly_income,credit_score,loan_amount,
                tenure_months,purpose,status,score,interest_rate,emi,dti,reasons)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (datetime.now().isoformat(timespec="seconds"), a.name, a.age,
             a.monthly_income, a.credit_score, a.loan_amount, a.tenure_months,
             a.purpose, d.status, d.score, d.interest_rate, d.emi, d.dti,
             "; ".join(d.reasons)),
        )


def show_history():
    init_db()
    with sqlite3.connect(DB_FILE) as con:
        rows = con.execute(
            "SELECT id, created, name, loan_amount, status, score FROM applications ORDER BY id DESC"
        ).fetchall()
    if not rows:
        print("No applications saved yet.")
        return
    print(f"{'ID':<4}{'Date':<21}{'Name':<18}{'Amount':>12}  {'Status':<15}{'Score':>6}")
    for r in rows:
        print(f"{r[0]:<4}{r[1]:<21}{r[2]:<18}{r[3]:>12,.0f}  {r[4]:<15}{r[5]:>6}")


# --------------------------------- UI -------------------------------------
def print_report(a: Applicant, d: Decision):
    print("\n" + "=" * 52)
    print(f" LOAN ASSESSMENT REPORT - {a.name}")
    print("=" * 52)
    print(f" Decision      : {d.status}")
    print(f" Risk score    : {d.score}/100")
    if d.interest_rate:
        print(f" Interest rate : {d.interest_rate}% p.a.")
        print(f" Monthly EMI   : {d.emi:,.2f}")
        print(f" Total DTI     : {d.dti:.0%}")
    print(" Reasons:")
    for r in d.reasons:
        print(f"   - {r}")
    print("=" * 52)


def ask(prompt, cast=str, default=None):
    while True:
        raw = input(f"{prompt}{f' [{default}]' if default is not None else ''}: ").strip()
        if not raw and default is not None:
            return default
        try:
            return cast(raw)
        except ValueError:
            print("  Invalid input, try again.")


def interactive():
    print("\n--- Smart Loan Approval and Assessment System ---")
    a = Applicant(
        name=ask("Applicant name"),
        age=ask("Age", int),
        monthly_income=ask("Monthly income", float),
        employment_years=ask("Years of employment", float),
        credit_score=ask("Credit score (300-900)", int),
        existing_emi=ask("Existing monthly EMIs", float, 0.0),
        loan_amount=ask("Loan amount requested", float),
        tenure_months=ask("Tenure (months)", int),
        purpose=ask(f"Purpose {list(PURPOSE_RISK)}", str, "personal"),
    )
    d = assess(a)
    print_report(a, d)
    save(a, d)
    print("Application saved to", DB_FILE)


def demo():
    samples = [
        Applicant("Asha Rao", 32, 85000, 8, 780, 8000, 600000, 60, "vehicle"),
        Applicant("Ravi Kumar", 27, 40000, 2, 640, 6000, 500000, 48, "personal"),
        Applicant("Meera Singh", 45, 30000, 12, 720, 18000, 900000, 60, "home"),
        Applicant("Tom Daniel", 24, 20000, 0.5, 600, 0, 200000, 36, "personal"),
    ]
    for a in samples:
        d = assess(a)
        print_report(a, d)
        save(a, d)


if __name__ == "__main__":
    init_db()
    if "--demo" in sys.argv:
        demo()
    elif "--history" in sys.argv:
        show_history()
    else:
        interactive()
