"""Deterministic language presentation and exact Hinglish command aliases.

No translation model is used. Never discard additional text from a decision.
"""
import re

MARKERS = re.compile(
    r"\b(?:mujhe|mera|mere|meri|chahiye|kuch|dikhao|batao|kar do|kardo|karo|"
    r"haan|han|nahi|nahin|pehla|pahla|pehli|dusra|doosra|teesra|tisra|wala|wali|"
    r"thoda|rupaye|ke andar|se allergy|kitna|kahan|kahaan|pichla|kam spicy)\b|[\u0900-\u097f]"
)
COMMANDS = {
    "haan, order kar do": "yes, place it",
    "haan order kar do": "yes, place it",
    "haan order kardo": "yes, place it",
    "haan place kar do": "yes, place it",
    "haan": "haan",
    "han": "haan",
    "हाँ": "haan",
    "हां": "haan",
    "हाँ, ऑर्डर कर दो": "yes, place it",
    "हाँ ऑर्डर कर दो": "yes, place it",
    "haan, cancel kar do": "yes, cancel it",
    "haan cancel kar do": "yes, cancel it",
    "haan cancel kardo": "yes, cancel it",
    "nahi, cancel mat karo": "no, keep it",
    "nahi cancel mat karo": "no, keep it",
    "nahi order mat karo": "no",
    "नहीं": "no",
    "mera order cancel kar do": "cancel my order",
    "order cancel kar do": "cancel my order",
    "order cancel karo": "cancel my order",
    "mera latest order cancel kar do": "cancel my latest order",
    "mera order kahan hai": "track my order",
    "mera order kahan hai?": "track my order",
    "mera order kahaan hai?": "track my order",
    "mera order track karo": "track my order",
    "order ka status batao": "track my order",
    "cart dikhao": "show my cart",
    "mera cart dikhao": "show my cart",
    "total kitna hai?": "show my cart",
    "order preview dikhao": "preview order",
    "mera order preview dikhao": "preview order",
}
EDITS = {
    "do kar do": {"action": "set_quantity", "quantity": 2},
    "2 kar do": {"action": "set_quantity", "quantity": 2},
    "teen kar do": {"action": "set_quantity", "quantity": 3},
    "3 kar do": {"action": "set_quantity", "quantity": 3},
    "ek kar do": {"action": "set_quantity", "quantity": 1},
    "1 kar do": {"action": "set_quantity", "quantity": 1},
    "thoda kam spicy wala chahiye": {"action": "replace", "less_spicy": True},
    "kam spicy wala chahiye": {"action": "replace", "less_spicy": True},
    "thoda kam spicy kar do": {"action": "replace", "less_spicy": True},
}


def language(text):
    return "hinglish" if MARKERS.search(text.casefold()) else "en"


def canonical(answer):
    return COMMANDS.get(" ".join(answer.split()), answer)


def exact_edit(answer):
    return EDITS.get(" ".join(answer.split()))


# Localize known phrases only; keep unknown error details and all catalogue
# names, quantities, prices, IDs and structured data unchanged.
PHRASES = {
    "Which of these options would you prefer?": "In options mein se kaunsa chahiye?",
    "Which of these options do you mean?": "In options mein se kaunsa wala?",
    "What dish or cuisine would you like?": "Kaunsi dish ya cuisine chahiye?",
    "Which dish would you like to add?": "Kaunsi dish add karni hai?",
    "Which dish would you like? Please request fresh options.": "Kaunsi dish chahiye? Pehle naye options maangiye.",
    "Which item should I change?": "Kaunsi item change karni hai?",
    "How many portions would you like?": "Kitne portions chahiye?",
    "What would you like instead?": "Uski jagah kya chahiye?",
    "No active preview. Would you like to review your cart?": "Abhi koi active preview nahi hai. Cart review karein?",
    "Please request a fresh preview to confirm.": "Confirm karne se pehle naya preview maangiye.",
    "No matching cancellation confirmation. Request cancellation again.": "Cancellation confirmation match nahi hui. Pehle cancellation request karein.",
    "No order placed. Your cart is unchanged.": "Order place nahi hua. Aapka cart unchanged hai.",
    "No cancellation made. Your order is unchanged.": "Order cancel nahi hua. Aapka order unchanged hai.",
    "Simulated order placed.": "Aapka simulated order place ho gaya!",
    "Simulated order cancelled.": "Aapka simulated order cancel ho gaya.",
    "Your cart is empty.": "Aapka cart khaali hai.",
    "No matching dish meets your restrictions.": "Aapki restrictions ke hisaab se koi dish nahi mili.",
    "That dish conflicts with your diet. Would you like an alternative?": "Yeh dish aapki diet se match nahi karti. Koi alternative chahiye?",
    "No suitable replacement. Your cart is unchanged.": "Suitable replacement nahi mila. Aapka cart unchanged hai.",
    "Your cart changed. Please review it again.": "Cart change ho gaya hai. Dobara review karein.",
    "No order has been placed in this chat.": "Is chat mein abhi koi order place nahi hua hai.",
    "No active orders to cancel.": "Cancel karne ke liye koi active order nahi hai.",
    "You have no orders to cancel.": "Aapka koi order nahi hai jo cancel ho sake.",
    "Which numbered order would you like to cancel?": "Kaunsa numbered order cancel karna hai?",
    "Which order would you like to cancel?": "Kaunsa order cancel karna hai?",
    "Cancel this simulated order?": "Yeh simulated order cancel kar dein?",
    "Cancellation is available only before preparation starts.": "Preparation shuru hone se pehle hi cancellation possible hai.",
    "Checkout is blocked. Remove or replace the conflicting item.": "Checkout blocked hai. Conflicting item remove ya replace karein.",
    "I can't verify an exclusion against the catalogue.": "Catalogue mein is allergy ya exclusion ko verify nahi kar sakta.",
    "With an empty cart, type ‘reset chat restrictions’ to start over.": "Naya start karne ke liye cart khaali hone par ‘reset chat restrictions’ type karein.",
    "Would you like another option?": "Koi aur option chahiye?",
    "Would you like to try another cuisine?": "Koi aur cuisine try karein?",
    "No matching open restaurant.": "Koi matching open restaurant nahi mila.",
    "Your cart is unchanged.": "Aapka cart unchanged hai.",
    "No delivered orders": "Abhi koi delivered order nahi",
    "What would you like to try?": "Kya try karna chahenge?",
}
STATUS = {
    "PLACED": "Order place ho gaya hai.",
    "ACCEPTED": "Restaurant ne order accept kar liya hai.",
    "PREPARING": "Aapka khana prepare ho raha hai.",
    "OUT_FOR_DELIVERY": "Aapka order delivery ke liye nikal gaya hai.",
    "DELIVERED": "Order deliver ho gaya hai.",
    "CANCELLED": "Order cancel ho gaya hai.",
}


def present(result, lang):
    if lang != "hinglish":
        return result
    message = result["message"]
    if result["status"] == "preview":
        total = result["cart"]["total"]
        old = re.match(r"Previous total ₹(\d+)\. ", message)
        prefix = f"Pehle total ₹{old[1]} tha. " if old else ""
        message = prefix + (
            f"₹{total} approve karein? Order place karne se pehle dobara confirmation maangunga."
            if result["next_action"] == "approve_amount" else
            f"₹{total} ka order place kar dein?"
        )
    elif result["status"] == "tracking":
        message = f"{STATUS.get(message, message)} ({message})" if message in STATUS else message
    else:
        message = re.sub(r"^I’ll exclude (.+?) from your food options\.",
                         r"Aapke food options se \1 exclude karunga.", message)
        message = re.sub(r"That dish conflicts with your (.+?) exclusion\.",
                         r"Yeh dish aapki \1 restriction se conflict karti hai.", message)
        message = re.sub(r"^That would exceed ₹(\d+) or conflict with your restrictions\.",
                         r"Isse ₹\1 ka budget exceed hoga ya restrictions se conflict hoga.", message)
        for source, target in PHRASES.items():
            message = message.replace(source, target)
    return {**result, "message": message}
