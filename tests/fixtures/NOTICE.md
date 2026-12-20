# Test fixtures: source and licence

Every JSON file in this folder is synthetic. The files have the shape of
answers from the Agri-food Data Portal API of the European Commission
(https://api.tech.ec.europa.eu/agrifood/api): the same keys, layout and
number formats, cut to a few records. They hold no portal data.

[`make_synthetic.py`](make_synthetic.py) writes their values. It reads the
files only for their shape and replaces every value field (prices,
quantities, areas, yields, weights, trade values, and the error answers'
time stamps) with a made-up value from a seeded random generator, so running
it again gives the same files; it fetches nothing. Derived fields are
recomputed from the made-up ones (`kgPerHead`, `yield`, `unitValue`,
`kgEquivalent`).

Kept as they are, so the client's parsing and filters are exercised as
before: the keys; the codes and labels (member states, products, categories,
stages, markets, units); the dates, weeks, months, years and marketing years
of each record; a missing price (`null`) and a zero (`0.0`, `"€,00"`); the
API's short error messages; and the lists of labels the code-list services
return.

These files are covered by the MIT License of this project.

Until 20 December 2026 the fixtures were real portal answers, trimmed
(© European Union, European Commission, DG AGRI, Agri-food Data Portal,
CC BY 4.0); their values were replaced on that day.
