"""Test setup: the shipped fee plan has no prices, so tests seed FAKE example prices here.
Nothing in this file is used by the running app."""
import fee_plan


def _rates_9_10(religion):
    return {"Maths": 700, "Physics": 700, "Chemistry": 700, "Computer": 700, "Biology": 700,
            "English": 600, "Urdu": 600, religion: 600, "Tarjuma": 600}


fee_plan.DEFAULT_CHOICE_GROUPS[:] = [["Computer", "Biology"]]
fee_plan.DEFAULT_PLAN["choice_groups"] = fee_plan.DEFAULT_CHOICE_GROUPS
fee_plan.DEFAULT_PLAN["classes"]["Class 9"].update(rates=_rates_9_10("Islamiat"), caps={"7": 4300, "8": 4500})
fee_plan.DEFAULT_PLAN["classes"]["Class 10"].update(rates=_rates_9_10("Pak Studies"), caps={"7": 4300, "8": 4500})
fee_plan.DEFAULT_TEST_PRICES[:] = [{
    "effective_from": "2026-12-01",
    "member": {"cap": 1000, "rates": {"Maths": 150, "Physics": 150, "Chemistry": 150, "English": 120, "Computer": 120,
                                      "Biology": 120, "Urdu": 100, "Islamiat": 100, "Pak Studies": 100, "Tarjuma": 100}},
    "walkin": {"cap": 1800, "rates": {"Maths": 250, "Physics": 250, "Chemistry": 250, "English": 200, "Computer": 200,
                                      "Biology": 200, "Urdu": 150, "Islamiat": 150, "Pak Studies": 150, "Tarjuma": 150}},
}]
