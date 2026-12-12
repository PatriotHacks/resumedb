"""FAKE sample resumes for demos and tests.

Every person, company, email, phone number and address below is invented.
Emails use the reserved example.com domain and phones use the 555 range.
"""

SAMPLE_RESUMES = [
    {
        "candidate_name": "Avery Quinlan",
        "email": "avery.quinlan@example.com",
        "phone": "(555) 010-1001",
        "location": "12 Maple Court, Springfield",
        "headline": "Senior Python Backend Engineer",
        "skills": ["Python", "Django", "Flask", "PostgreSQL", "AWS", "Docker", "REST APIs", "Redis"],
        "years_experience": 8,
        "text": """Avery Quinlan
Senior Python Backend Engineer
avery.quinlan@example.com | (555) 010-1001 | 12 Maple Court, Springfield

SUMMARY
Backend engineer with 8 years of experience building scalable web services in Python.

EXPERIENCE
Lead Backend Engineer, Northwind Widgets (2020 - present)
- Designed REST APIs in Django and Flask serving 2M requests/day.
- Migrated PostgreSQL databases to AWS RDS; introduced Redis caching.
- Containerised services with Docker and deployed on AWS ECS.
Backend Developer, Contoso Analytics (2016 - 2020)
- Built data ingestion pipelines in Python; wrote unit tests with pytest.

EDUCATION
B.S. Computer Science, State Technical University

SKILLS
Python, Django, Flask, PostgreSQL, AWS, Docker, Redis, REST APIs, pytest, CI/CD
""",
    },
    {
        "candidate_name": "Jordan Mbeki-Larsen",
        "email": "jordan.ml@example.com",
        "phone": "(555) 010-1002",
        "location": "400 Harbor Rd, Port Elsewhere",
        "headline": "Data Engineer",
        "skills": ["Python", "SQL", "Apache Spark", "Airflow", "Snowflake", "dbt", "AWS"],
        "years_experience": 5,
        "text": """Jordan Mbeki-Larsen
Data Engineer
jordan.ml@example.com | (555) 010-1002 | 400 Harbor Rd, Port Elsewhere

SUMMARY
Data engineer with 5 years designing batch and streaming pipelines.

EXPERIENCE
Data Engineer, Fabrikam Retail (2021 - present)
- Built Airflow DAGs orchestrating Apache Spark jobs on AWS EMR.
- Modelled warehouse tables in Snowflake using dbt; wrote complex SQL.
Junior Data Engineer, Tailspin Logistics (2019 - 2021)
- Maintained Python ETL scripts and Kafka consumers.

EDUCATION
M.S. Data Science, Lakeside University

SKILLS
Python, SQL, Apache Spark, Airflow, Snowflake, dbt, Kafka, AWS
""",
    },
    {
        "candidate_name": "Priya Castellanos",
        "email": "priya.c@example.com",
        "phone": "(555) 010-1003",
        "location": "8 Elm St, Riverbend",
        "headline": "Frontend Engineer (React)",
        "skills": ["JavaScript", "TypeScript", "React", "Next.js", "CSS", "Jest", "Figma"],
        "years_experience": 6,
        "text": """Priya Castellanos
Frontend Engineer
priya.c@example.com | (555) 010-1003 | 8 Elm St, Riverbend

SUMMARY
Frontend engineer with 6 years building accessible, fast web applications.

EXPERIENCE
Senior Frontend Engineer, Litware Media (2021 - present)
- Led migration of a large React codebase to TypeScript and Next.js.
- Built a design system with Figma designers; improved accessibility to WCAG AA.
Frontend Developer, Adventure Works Online (2018 - 2021)
- Developed JavaScript single-page apps; wrote tests with Jest.

EDUCATION
B.A. Interactive Media, Coastal College

SKILLS
JavaScript, TypeScript, React, Next.js, HTML, CSS, Jest, Accessibility, Figma
""",
    },
    {
        "candidate_name": "Morgan Okonkwo",
        "email": "morgan.o@example.com",
        "phone": "(555) 010-1004",
        "location": "77 Hilltop Ave, Granite Falls",
        "headline": "DevOps / Site Reliability Engineer",
        "skills": ["Kubernetes", "Terraform", "AWS", "Docker", "Linux", "Prometheus", "Python", "CI/CD"],
        "years_experience": 7,
        "text": """Morgan Okonkwo
DevOps / Site Reliability Engineer
morgan.o@example.com | (555) 010-1004 | 77 Hilltop Ave, Granite Falls

SUMMARY
SRE with 7 years running production infrastructure at scale.

EXPERIENCE
Senior SRE, Woodgrove Payments (2020 - present)
- Operate 40 Kubernetes clusters on AWS EKS; infrastructure as code in Terraform.
- Built Prometheus/Grafana monitoring and on-call runbooks; cut incidents by 35%.
DevOps Engineer, Proseware Inc (2017 - 2020)
- Built CI/CD pipelines with GitHub Actions; Linux administration; Python tooling.

EDUCATION
B.S. Information Systems, Northern State University
AWS Certified Solutions Architect – Associate

SKILLS
Kubernetes, Terraform, AWS, Docker, Linux, Prometheus, Grafana, Python, CI/CD
""",
    },
    {
        "candidate_name": "Sam Ridley-Novak",
        "email": "sam.rn@example.com",
        "phone": "(555) 010-1005",
        "location": "3 Orchard Lane, Pinecrest",
        "headline": "Project Manager (PMP)",
        "skills": ["Project Management", "Agile", "Scrum", "Jira", "Stakeholder Management", "Budgeting"],
        "years_experience": 10,
        "text": """Sam Ridley-Novak
Project Manager, PMP
sam.rn@example.com | (555) 010-1005 | 3 Orchard Lane, Pinecrest

SUMMARY
PMP-certified project manager with 10 years delivering IT and construction projects.

EXPERIENCE
Senior Project Manager, Blue Yonder Builders (2018 - present)
- Managed portfolios up to $12M; stakeholder management across 6 departments.
- Introduced Agile and Scrum ceremonies to the software delivery team; tracked work in Jira.
Project Coordinator, Margie's Travel Group (2014 - 2018)
- Budgeting, scheduling, vendor management.

EDUCATION
MBA, Riverside Business School
PMP Certification; Certified ScrumMaster (CSM)

SKILLS
Project Management, Agile, Scrum, Jira, Stakeholder Management, Budgeting, Risk Management
""",
    },
    {
        "candidate_name": "Taylor Haddad",
        "email": "taylor.h@example.com",
        "phone": "(555) 010-1006",
        "location": "19 Brook St, Millvale",
        "headline": "Machine Learning Engineer",
        "skills": ["Python", "PyTorch", "TensorFlow", "scikit-learn", "NLP", "SQL", "Docker", "AWS"],
        "years_experience": 4,
        "text": """Taylor Haddad
Machine Learning Engineer
taylor.h@example.com | (555) 010-1006 | 19 Brook St, Millvale

SUMMARY
ML engineer with 4 years shipping NLP and recommendation models to production.

EXPERIENCE
ML Engineer, Alpine Ski House Digital (2022 - present)
- Trained PyTorch transformer models for NLP classification; served via Docker on AWS SageMaker.
- Built feature pipelines in Python and SQL.
Data Scientist, Wingtip Toys (2020 - 2022)
- Built churn models with scikit-learn and TensorFlow.

EDUCATION
M.S. Computer Science (Machine Learning), Lakeside University

SKILLS
Python, PyTorch, TensorFlow, scikit-learn, NLP, SQL, Docker, AWS, MLOps
""",
    },
    {
        "candidate_name": "Riley Fontaine",
        "email": "riley.f@example.com",
        "phone": "(555) 010-1007",
        "location": "250 Cedar Blvd, Lakeshore",
        "headline": "Junior Python Developer",
        "skills": ["Python", "Flask", "SQL", "Git", "HTML", "CSS"],
        "years_experience": 1.5,
        "text": """Riley Fontaine
Junior Python Developer
riley.f@example.com | (555) 010-1007 | 250 Cedar Blvd, Lakeshore

SUMMARY
Junior developer with 1.5 years of professional Python experience.

EXPERIENCE
Software Developer, Graphic Design Institute (2023 - present)
- Built internal Flask web apps and SQL reports; maintained Git workflows.
Intern, City Library Systems (2022)
- Wrote Python scripts to clean catalogue data.

EDUCATION
B.S. Computer Science, Coastal College

SKILLS
Python, Flask, SQL, Git, HTML, CSS
""",
    },
    {
        "candidate_name": "Casey Delacroix-Ito",
        "email": "casey.di@example.com",
        "phone": "(555) 010-1008",
        "location": "61 Summit Way, Ridgefield",
        "headline": "Cybersecurity Analyst",
        "skills": ["Security Operations", "SIEM", "Splunk", "Incident Response", "Network Security", "Python", "CISSP"],
        "years_experience": 6,
        "text": """Casey Delacroix-Ito
Cybersecurity Analyst
casey.di@example.com | (555) 010-1008 | 61 Summit Way, Ridgefield

SUMMARY
Security analyst with 6 years in security operations and incident response.

EXPERIENCE
Senior SOC Analyst, Trey Research Bank (2020 - present)
- Lead incident response for a 24/7 SOC; tuned Splunk SIEM detections.
- Automated triage with Python; performed network security reviews.
Security Analyst, Lucerne Publishing (2018 - 2020)
- Vulnerability management and phishing investigations.

EDUCATION
B.S. Cybersecurity, Northern State University
CISSP; CompTIA Security+

SKILLS
SIEM, Splunk, Incident Response, Network Security, Threat Hunting, Python
""",
    },
    {
        "candidate_name": "Drew Abernathy",
        "email": "drew.a@example.com",
        "phone": "(555) 010-1009",
        "location": "5 Willow Path, Fairhaven",
        "headline": "Full-Stack Engineer",
        "skills": ["Python", "Django", "React", "TypeScript", "PostgreSQL", "Docker", "GCP"],
        "years_experience": 5,
        "text": """Drew Abernathy
Full-Stack Engineer
drew.a@example.com | (555) 010-1009 | 5 Willow Path, Fairhaven

SUMMARY
Full-stack engineer with 5 years across Python backends and React frontends.

EXPERIENCE
Full-Stack Engineer, Southridge Video (2021 - present)
- Built Django REST APIs backed by PostgreSQL and React/TypeScript frontends.
- Deployed services with Docker on Google Cloud (GCP).
Software Engineer, Humongous Insurance (2019 - 2021)
- Maintained Python microservices; wrote integration tests.

EDUCATION
B.S. Software Engineering, State Technical University

SKILLS
Python, Django, React, TypeScript, PostgreSQL, Docker, GCP, REST APIs
""",
    },
    {
        "candidate_name": "Jamie Westbrook",
        "email": "jamie.w@example.com",
        "phone": "(555) 010-1010",
        "location": "90 Lantern Sq, Oakmont",
        "headline": "Financial Analyst",
        "skills": ["Financial Modeling", "Excel", "SQL", "Power BI", "Forecasting", "CFA Level II"],
        "years_experience": 4,
        "text": """Jamie Westbrook
Financial Analyst
jamie.w@example.com | (555) 010-1010 | 90 Lantern Sq, Oakmont

SUMMARY
Financial analyst with 4 years in FP&A and forecasting.

EXPERIENCE
Financial Analyst, Fourth Coffee Holdings (2021 - present)
- Built financial models and rolling forecasts in Excel; dashboards in Power BI.
- Wrote SQL queries against the finance data warehouse.
Analyst, Relecloud Partners (2020 - 2021)
- Variance analysis and budgeting support.

EDUCATION
B.S. Finance, Riverside Business School
CFA Level II candidate

SKILLS
Financial Modeling, Excel, SQL, Power BI, Forecasting, Budgeting
""",
    },
]

SAMPLE_PEOPLE = [
    # name, email, role
    ("Demo Recruiter", "recruiter@example.com", "recruiter"),
    ("Demo Admin", "admin@example.com", "admin"),
]
