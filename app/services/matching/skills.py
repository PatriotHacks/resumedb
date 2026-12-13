"""Skills and certifications dictionary used by rule-based matching.

EDIT THIS FILE to teach the matcher new skills. Each entry maps the
canonical name (what recruiters see) to the spellings that count as the same
skill. Matching is case-insensitive and whole-word, so "Java" never matches
"JavaScript" and "SQL" never matches inside "PostgreSQL".

Tips for adding entries:
  - Keep aliases specific. Very short or common-English aliases (e.g. "Go",
    "R", "ML") cause false matches, so prefer "golang" or a longer phrase.
  - If a skill implies another (PostgreSQL implies SQL), add it to IMPLIES.
"""
from __future__ import annotations

from typing import Dict, List

SKILLS: Dict[str, List[str]] = {
    # Languages
    "Python": ["python"],
    "Java": ["java"],
    "JavaScript": ["javascript", "js", "ecmascript"],
    "TypeScript": ["typescript"],
    "C#": ["c#", "csharp"],
    "C++": ["c++", "cpp"],
    "Golang": ["golang"],
    "Ruby": ["ruby"],
    "PHP": ["php"],
    "Kotlin": ["kotlin"],
    "Swift": ["swift"],
    "Rust": ["rust"],
    "Scala": ["scala"],
    "SQL": ["sql"],
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3"],
    # Frameworks / libraries
    "Django": ["django"],
    "Flask": ["flask"],
    "FastAPI": ["fastapi"],
    "Ruby on Rails": ["ruby on rails", "rails"],
    "Spring Boot": ["spring boot"],
    ".NET": [".net", "dotnet", "asp.net"],
    "React": ["react", "react.js", "reactjs"],
    "Next.js": ["next.js", "nextjs"],
    "Vue": ["vue", "vue.js", "vuejs"],
    "Angular": ["angular"],
    "Node.js": ["node.js", "nodejs"],
    "Jest": ["jest"],
    "pytest": ["pytest"],
    "PyTorch": ["pytorch"],
    "TensorFlow": ["tensorflow"],
    "scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    # Data / storage
    "PostgreSQL": ["postgresql", "postgres", "psql"],
    "MySQL": ["mysql"],
    "SQL Server": ["sql server", "mssql"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "elastic search"],
    "Apache Spark": ["apache spark", "spark", "pyspark"],
    "Kafka": ["kafka", "apache kafka"],
    "Airflow": ["airflow", "apache airflow"],
    "Snowflake": ["snowflake"],
    "dbt": ["dbt"],
    # Cloud / DevOps
    "AWS": ["aws", "amazon web services"],
    "GCP": ["gcp", "google cloud", "google cloud platform"],
    "Azure": ["azure", "microsoft azure"],
    "Docker": ["docker"],
    "Kubernetes": ["kubernetes", "k8s", "eks", "gke", "aks"],
    "Terraform": ["terraform"],
    "Ansible": ["ansible"],
    "Linux": ["linux"],
    "CI/CD": ["ci/cd", "continuous integration", "continuous delivery", "continuous deployment"],
    "GitHub Actions": ["github actions"],
    "Jenkins": ["jenkins"],
    "Git": ["git"],
    "Prometheus": ["prometheus"],
    "Grafana": ["grafana"],
    # APIs / architecture
    "REST APIs": ["rest apis", "rest api", "restful"],
    "GraphQL": ["graphql"],
    "Microservices": ["microservices", "microservice"],
    # ML / data science
    "Machine Learning": ["machine learning"],
    "NLP": ["nlp", "natural language processing"],
    "MLOps": ["mlops"],
    # Frontend / design
    "Figma": ["figma"],
    "Accessibility": ["accessibility", "wcag", "a11y"],
    # Security
    "SIEM": ["siem"],
    "Splunk": ["splunk"],
    "Incident Response": ["incident response"],
    "Network Security": ["network security"],
    "Threat Hunting": ["threat hunting"],
    "Penetration Testing": ["penetration testing", "pen testing", "pentesting"],
    "Vulnerability Management": ["vulnerability management"],
    # Business / finance / delivery
    "Project Management": ["project management", "project manager"],
    "Stakeholder Management": ["stakeholder management"],
    "Risk Management": ["risk management"],
    "Agile": ["agile"],
    "Scrum": ["scrum"],
    "Jira": ["jira"],
    "Budgeting": ["budgeting", "budgets"],
    "Forecasting": ["forecasting", "forecasts"],
    "Financial Modeling": ["financial modeling", "financial modelling", "financial models"],
    "Excel": ["excel", "microsoft excel"],
    "Power BI": ["power bi", "powerbi"],
    "Tableau": ["tableau"],
    "Salesforce": ["salesforce"],
    # Computer-science fundamentals (named in many software job descriptions)
    "Data Structures": ["data structures", "data structure"],
    "Algorithms": ["algorithms", "algorithm", "algorithmic"],
    "Object-Oriented Design": ["object-oriented design", "object oriented design",
                               "object-oriented programming", "object oriented programming",
                               "object-oriented", "object oriented", "oop", "ood"],
    "Distributed Systems": ["distributed systems", "distributed system", "distributed computing"],
    "Databases": ["databases", "database", "rdbms", "nosql", "relational databases"],
    "Networking": ["networking", "computer networking", "network protocols", "tcp/ip"],
}

# Knowing the key skill implies knowing these (evidence is shown as "implied by").
IMPLIES: Dict[str, List[str]] = {
    "PostgreSQL": ["SQL", "Databases"],
    "MySQL": ["SQL", "Databases"],
    "SQL Server": ["SQL", "Databases"],
    "SQL": ["Databases"],
    "MongoDB": ["Databases"],
    "Redis": ["Databases"],
    "Snowflake": ["Databases"],
    "Elasticsearch": ["Databases"],
    "Kafka": ["Distributed Systems"],
    "Apache Spark": ["Distributed Systems"],
    "Microservices": ["Distributed Systems"],
    "Network Security": ["Networking"],
    "TypeScript": ["JavaScript"],
    "Next.js": ["React", "JavaScript"],
    "React": ["JavaScript"],
}

# Certifications are scored separately from skills.
CERTIFICATIONS: Dict[str, List[str]] = {
    "PMP": ["pmp", "project management professional"],
    "Certified ScrumMaster": ["certified scrummaster", "certified scrum master", "csm"],
    "PRINCE2": ["prince2"],
    "ITIL": ["itil"],
    "Six Sigma": ["six sigma", "lean six sigma"],
    "CISSP": ["cissp"],
    "CISM": ["cism"],
    "CompTIA Security+": ["comptia security+", "security+"],
    "AWS Certified": ["aws certified", "aws certification"],
    "Azure Certified": ["azure certified", "azure certification", "microsoft certified"],
    "Google Cloud Certified": ["google cloud certified", "gcp certified"],
    "CKA": ["cka", "certified kubernetes administrator"],
    "CFA": ["cfa", "chartered financial analyst"],
    "CPA": ["cpa", "certified public accountant"],
}
