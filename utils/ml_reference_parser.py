import spacy

nlp = spacy.load("en_core_web_sm")

def parse_reference(reference):

    doc = nlp(reference)

    authors = []
    year = None
    title = []

    for ent in doc.ents:

        if ent.label_ == "PERSON":
            authors.append(ent.text)

        if ent.label_ == "DATE":
            year = ent.text

    for token in doc:

        if token.pos_ == "PROPN":
            title.append(token.text)

    return {
        "authors": authors,
        "year": year,
        "title": " ".join(title)
    }