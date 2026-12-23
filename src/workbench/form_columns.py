"""Where each printed column sits on the census forms, as fractions of the paper's width.

Used to propose table layouts (discovery) and to bring the scan to the field being
reviewed. Column positions steer the view. They never crop or read a cell.
"""

# Vertical rules measured on sample sheets. Each entry holds the paper width, the x of
# every rule, and the field in each gap that has one. The original forms use one full
# name column, even when the curated workbook splits names.
FORM_RULES = {
    1850: (1411, [160, 211, 262, 540, 579, 617, 656, 864, 938, 1145, 1172, 1199, 1226, 1336],
           {0: "Dwelling Number", 1: "Family Number", 2: "Name", 3: "Age", 4: "Gender",
            5: "Race", 6: "Occupation", 7: "Value of Real Estate", 8: "Birth Place",
            9: "Married within the Year", 10: "Attended School", 11: "Cannot Read, Write",
            12: "Condition"}),
    1880: (1361, [66, 90, 112, 144, 173, 340, 364, 388, 411, 443, 524, 541, 557, 574,
                  591, 732, 764, 854, 870, 886, 903, 920, 936, 960, 984, 1008, 1120, 1203, 1287],
           {0: "Street", 2: "Dwelling Number", 3: "Family Number", 4: "Name",
            5: "Race", 6: "Gender", 7: "Age", 8: "Birth Month", 9: "Relation to Head of House",
            11: "Marital Status", 13: "Married During Census Year", 14: "Occupation",
            15: "Months Not Employed", 16: "Sick", 17: "Blind", 18: "Deaf and Dumb",
            19: "Idiotic", 20: "Insane", 21: "Maimed, Crippled, or Bedridden",
            22: "Attended School", 23: "Cannot Read", 24: "Cannot Write",
            25: "Birthplace", 26: "Father's Birthplace", 27: "Mother's Birthplace"}),
    1910: (1600, [73, 92, 121, 151, 180, 368, 454, 473, 497, 516, 539, 557, 576, 595,
                  698, 801, 905, 928, 953, 1034, 1131, 1229, 1261, 1285, 1309, 1334, 1357,
                  1382, 1406, 1425, 1443, 1462, 1484, 1508, 1533],
           {0: "Street Name", 2: "Dwelling Number", 3: "Family Number", 4: "Name",
            5: "Relationship", 6: "Gender", 7: "Race", 8: "Age", 9: "Marital Status",
            10: "Number of Years of Present Marriage", 11: "Number of Children Born",
            12: "Number of Children Living",
            13: "Birthplace", 14: "Father's Birthplace", 15: "Mother's Birthplace",
            16: "Immigration Year", 17: "Naturalization Status", 18: "Able to Speak English",
            19: "Occupation", 20: "Industry", 21: "Self Employed or Not",
            22: "Out of Work on April 15", 23: "Number of Weeks Out of Work", 24: "Can Read",
            25: "Can Write", 26: "Attended School", 27: "Own or Rent", 28: "Home owned",
            29: "Farm or House", 31: "Survivor of Confederate or Union of Army or Navy",
            32: "Blind", 33: "Deaf and Dumb"}),
    1950: (981, [67, 78, 104, 129, 154, 177, 189, 311, 360, 390, 407, 429, 454, 536, 558,
                 583, 614, 635, 656, 681, 768, 855, 873, 924],
           {0: "Street Name", 1: "House Number", 2: "Dwelling Number", 3: "Farm",
            4: "House on 3+ Acres?", 5: "Questionnaire Number", 6: "Name",
            7: "Relation to Head of House", 8: "Race", 9: "Gender", 10: "Age",
            11: "Marital Status", 12: "Birth Place", 13: "Citizenship",
            14: "Occupation Category", 15: "Worked Last Week", 16: "Seeking Work",
            17: "Employment Status", 18: "Hours Worked", 19: "Occupation", 20: "Industry",
            21: "Worker Class"}),
}

# Percent of the row strip's width, read from National Archives sheets of each form.
_READ = {
    1860: {"Dwelling Number": (7.7, 11.4), "Family Number": (11.4, 15.1), "Name": (15.1, 31.8),
           "Age": (31.8, 34.7), "Gender": (34.7, 37.5), "Race": (37.5, 40.4),
           "Occupation": (40.4, 55.6), "Real Estate Value": (55.6, 61.3),
           "Personal Estate Value": (61.3, 67.0), "Birth Place": (67.0, 79.8),
           "Married Within Year": (79.8, 81.8), "Attended School": (81.8, 83.8),
           "Cannot Read, Write": (83.8, 85.8), "Disability Condition": (85.8, 93.8)},
    1870: {"Dwelling Number": (4.9, 7.6), "Family Number": (7.6, 10.4), "Name": (10.4, 24.7),
           "Age": (24.7, 27.4), "Gender": (27.4, 29.6), "Race": (29.6, 31.7),
           "Occupation": (31.7, 45.4), "Real Estate Value": (45.4, 50.2),
           "Personal Estate Value": (50.2, 54.8), "Birthplace": (54.8, 66.6),
           "Father of Foreign Birth": (66.6, 68.8), "Mother of Foreign Birth": (68.8, 70.9),
           "Birth Month": (70.9, 73.6), "Marriage Month": (73.6, 76.3),
           "Attended School": (76.3, 77.8), "Cannot Read": (77.8, 79.3),
           "Cannot Write": (79.3, 80.8), "Condition": (80.8, 86.6),
           "Male Citizen Over 21": (86.6, 88.8), "Denied Voting Rights": (88.8, 92.8)},
    1900: {"Street": (5.7, 7.2), "House Number": (7.2, 9.3),
           "Number of Dwelling in Order of Visitation": (9.3, 11.2), "Family Number": (11.2, 13.0),
           "Name": (13.0, 25.1), "Relationship": (25.1, 30.5), "Race": (30.5, 32.0),
           "Gender": (32.0, 33.4), "Birth Month": (33.4, 35.9), "Birth Year": (35.9, 38.1),
           "Age": (38.1, 39.5), "Marital Status": (39.5, 40.9), "Years Married": (40.9, 42.4),
           "Number of Children Born": (42.4, 43.9), "Number of Children Living": (43.9, 45.3),
           "Birthplace": (45.3, 52.7), "Father's Birthplace": (52.7, 60.1),
           "Mother's Birthplace": (60.1, 67.5), "Immigration Year": (67.5, 69.6),
           "Years in US": (69.6, 71.1), "Naturalization": (71.1, 73.0),
           "Occupation": (73.0, 82.3), "Months Not Employed": (82.3, 83.8),
           "Attended School": (83.8, 85.2), "Can Read": (85.2, 87.1), "Can Write": (87.1, 89.1),
           "Can Speak English": (89.1, 90.9), "House Owned or Rented": (90.9, 92.4),
           "House Owned Free or Mortgaged": (92.4, 93.7), "Farm or House": (93.7, 95.2),
           "Number of Farm Schedule": (95.2, 97.2)},
    1920: {"Street": (4.2, 5.4), "House Number": (5.4, 7.4), "Dwelling Number": (7.4, 9.0),
           "Family Number": (9.0, 10.5), "Name": (10.5, 21.6), "Relationship": (21.6, 26.7),
           "Home Owned or Rented": (26.7, 27.8), "Home Free or Mortgaged": (27.8, 28.9),
           "Sex": (28.9, 30.1), "Race": (30.1, 31.7), "Age": (31.7, 33.3),
           "Marital Status": (33.3, 34.7), "Immigration Year": (34.7, 36.3),
           "Naturalization Status": (36.3, 37.8), "Naturalization Year": (37.8, 39.3),
           "Attended School": (39.3, 40.8), "Able to read": (40.8, 42.3),
           "Able to Write": (42.3, 43.7), "Birthplace": (43.7, 50.0),
           "Native Tongue": (50.0, 55.2), "Father's Birthplace": (55.2, 61.7),
           "Father's Native Tongue": (61.7, 66.8), "Mother's Birthplace": (66.8, 73.2),
           "Mother's Native Tongue": (73.2, 78.3), "Able to Speak English": (78.3, 79.7),
           "Occupation": (79.7, 85.8), "Industry": (85.8, 92.0),
           "Employment Field": (92.0, 94.0), "Number of Farm Schedule": (94.0, 95.6)},
    1930: {"Street Address": (4.0, 5.1), "House Number": (5.1, 6.9), "Dwelling Number": (6.9, 8.4),
           "Family Number": (8.4, 9.9), "Name": (9.9, 20.3), "Relation to Head": (20.3, 24.5),
           "Home Owned or Rented": (24.5, 25.6), "Home Value": (25.6, 28.3),
           "Radio Set": (28.3, 29.4), "Lives on Farm": (29.4, 31.0),
           "Gender": (31.0, 32.1), "Race": (32.1, 33.6), "Age": (33.6, 35.0),
           "Marital Status": (35.0, 36.5), "Age at First Marriage": (36.5, 37.6),
           "Attended School": (37.6, 39.0), "Able to Read and Write": (39.0, 40.6),
           "Birthplace": (40.6, 46.8), "Father's Birthplace": (46.8, 53.1),
           "Mother's Birthplace": (53.1, 59.5), "Language Spoken": (59.5, 63.7),
           "Immigration Year": (67.8, 69.6), "Naturalization": (69.6, 71.0),
           "Able to Speak English": (71.0, 72.5), "Occupation": (72.5, 78.3),
           "Industry": (78.3, 84.1), "Class of Worker": (86.5, 87.7),
           "Employment": (87.7, 89.2), "Veteran": (91.3, 92.8), "War": (92.8, 94.4),
           "Number of Farm Schedule": (94.4, 95.9)},
    1940: {"Street Name": (6.1, 7.2), "House Number": (7.2, 8.9), "Family Number": (8.9, 10.1),
           "House Owned or Rented": (10.1, 11.1), "Value of Home": (11.1, 13.3),
           "Name": (15.1, 24.1), "Relation to Head of House": (24.1, 27.9), "Gender": (28.7, 30.0),
           "Race": (30.0, 31.2), "Age": (31.2, 32.8), "Marital Status": (32.8, 34.1),
           "Attended School or College": (34.1, 35.2), "Highest Grade Completed": (35.2, 36.3),
           "Birthplace": (37.4, 42.2), "Citizenship": (43.4, 44.6),
           "Residence City in 1935": (44.6, 48.6), "Residence County in 1935": (48.6, 52.4),
           "Residence State in 1935": (52.4, 56.2), "Live on Farm": (56.2, 57.3),
           "Employed for Pay": (59.4, 60.9), "Public Emergency Work": (60.9, 62.3),
           "Seeking Work": (62.3, 63.8), "Employment History": (63.8, 65.2),
           "Employment Details": (65.2, 67.0), "Employment Code": (67.0, 67.8),
           "Hours Worked Week Prior to Census": (67.8, 69.9),
           "Duration of Unemployment": (69.9, 72.2), "Occupation": (72.2, 77.6),
           "Industry": (77.6, 83.1), "Class of Worker": (83.1, 84.2),
           "Weeks Worked in 1939": (88.2, 89.4), "Income": (89.4, 91.5),
           "Income Other Sources": (91.5, 93.0)},
}
_PAD = .008  # row_grid widens the paper by this much on each side.


def printed_rules(year: int):
    """(paper width, rules, {gap: field}) for a form, or None if it was never measured."""
    if year in FORM_RULES:
        return FORM_RULES[year]
    if year not in _READ:
        return None
    rules = sorted({edge for span in _READ[year].values() for edge in span})
    return 100, rules, {rules.index(left): name for name, (left, _) in _READ[year].items()}


def field_spans(year: int) -> dict[str, tuple[float, float]]:
    """{field: (left, right)} across the row strip that the crop endpoint returns."""
    if year in FORM_RULES:
        width, rules, names = FORM_RULES[year]
        at = [_PAD + x / width * (1 - 2*_PAD) for x in rules]
        spans = {name: (at[i], at[i+1]) for i, name in names.items()}
    else:
        spans = {name: (a/100, b/100) for name, (a, b) in _READ.get(year, {}).items()}
    if "Name" in spans:
        spans["Surname"] = spans["Given Name"] = spans.pop("Name")
    return spans
