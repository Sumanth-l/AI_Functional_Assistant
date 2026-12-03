from types import SimpleNamespace

from app.services.feature_analysis_service import extract_api_endpoints, _model_definitions
from app.services.prisma_schema_service import parse_prisma_schemas
from app.services.workflow_analysis_service import analyze_workflows


def _file(path, content):
    return SimpleNamespace(path=path, content=content)


def test_prisma_models_fields_keys_enums_indexes_and_relationship_cardinality():
    schema = _file("packages/api/prisma/schema.prisma", """\
enum Status {
  OPEN
  CLOSED @map("closed")
}

enum TagKind {
  SYSTEM
  USER
}

model User {
  id      String   @id @default(uuid())
  email   String   @unique @map("email_address")
  status  Status  @default(OPEN)
  posts   Post[]
  profile Profile?

  @@index([email], map: "user_email_idx")
  @@map("users")
}

model Post {
  id       Int    @id @default(autoincrement())
  authorId String
  author   User   @relation(fields: [authorId], references: [id], onDelete: Cascade)
  tags     Tag[]
}

model Profile {
  id     String @id
  userId String @unique
  user   User   @relation(fields: [userId], references: [id])
}

model Tag {
  id    Int    @id
  kind  TagKind
  posts Post[]
}
""")

    result = parse_prisma_schemas([schema])
    models = {model["name"]: model for model in result["models"]}
    user_fields = {field["name"]: field for field in models["User"]["fields"]}

    assert models["User"]["schema_source"] == "prisma_schema"
    assert models["User"]["mapped_name"] == "users"
    assert models["User"]["primary_key"] == ["id"]
    assert models["User"]["indexes"][0]["fields"] == ["email"]
    assert user_fields["id"]["required"] is True
    assert user_fields["profile"]["optional"] is True
    assert user_fields["email"]["mapped_name"] == "email_address"
    assert user_fields["email"]["unique"] is True
    assert user_fields["status"]["allowed_values"] == ["OPEN", "CLOSED"]
    assert {enum["name"] for enum in result["enums"]} == {"Status", "TagKind"}
    relations = {(item["source_model"], item["target_model"], item["cardinality"])
        for item in result["relationships"]}
    assert ("User", "Post", "one_to_many") in relations
    assert ("User", "Profile", "one_to_one") in relations
    assert ("Post", "Tag", "many_to_many") in relations
    assert all(item["schema_source"] == "prisma_schema" for item in result["relationships"])


def test_discovers_multiple_prisma_schemas_and_resolves_relations_per_schema_group():
    files = [
        _file("services/billing/prisma/schema.prisma", """\
model Account {
  id String @id
  invoices Invoice[]
}
model Invoice {
  id String @id
  accountId String
  account Account @relation(fields: [accountId], references: [id])
}
"""),
        _file("services/identity/schema/custom.prisma", """\
model Account {
  id Int @id
  name String?
}
"""),
    ]

    result = parse_prisma_schemas(files)

    assert len(result["models"]) == 3
    accounts = [model for model in result["models"] if model["name"] == "Account"]
    assert {model["schema_file"] for model in accounts} == {
        "services/billing/prisma/schema.prisma", "services/identity/schema/custom.prisma"}
    assert any(item["source_model"] == "Account" and item["target_model"] == "Invoice"
        for item in result["relationships"])
    identity_account = next(model for model in accounts if model["schema_group"] == "services/identity/schema")
    assert next(field for field in identity_account["fields"] if field["name"] == "name")["optional"] is True


def test_prisma_model_operations_flow_into_feature_and_workflow_analysis():
    files = [
        _file("prisma/schema.prisma", """\
model Account {
  id String @id
  profiles Profile[]
}
model Profile {
  id String @id
  accountId String
  account Account @relation(fields: [accountId], references: [id])
}
"""),
        _file("server.ts", "import { profileRouter } from './profile.routes';\napp.use('/api/profiles', profileRouter);\n"),
        _file("profile.routes.ts", "import { profileController } from './profile.controller';\nrouter.post('/', profileController.create);\n"),
        _file("profile.controller.ts", "import { profileService } from './profile.service';\nasync function create(req, res) { return profileService.create(req.body); }\n"),
        _file("profile.service.ts", "async function create(data) { return prisma.profile.create({ data }); }\n"),
        _file("web/profileApi.ts", "const create = (data) => apiRequest('/api/profiles', { method: 'POST' });\n"),
        _file("web/ProfileForm.tsx", "import { create } from './profileApi';\nfunction submit() { create(form); }\n"),
    ]
    entities = [
        SimpleNamespace(entity_type="api_route", name="POST /", file_path="profile.routes.ts", line_start=2, line_end=2),
        SimpleNamespace(entity_type="method", name="create", file_path="profile.controller.ts", line_start=2, line_end=2),
        SimpleNamespace(entity_type="method", name="create", file_path="profile.service.ts", line_start=1, line_end=1),
    ]

    endpoints = extract_api_endpoints(files, entities)
    schema_models = {model["name"]: model for model in _model_definitions(files)}
    operation = endpoints[0]["backend_trace"]["database_operations"][0]
    workflows = analyze_workflows(files, [], endpoints, [])

    assert operation["orm"] == "prisma"
    assert operation["model_name"] == "Profile"
    assert schema_models["Profile"]["schema_source"] == "prisma_schema"
    assert schema_models["Profile"]["relationships"][0]["target_model"] == "Account"
    assert workflows[0]["affected_models"] == ["Profile"]
    assert any("directly addresses model Profile" in step["system_action"] for step in workflows[0]["steps"])
    assert any("does not by itself prove" in step["system_action"] for step in workflows[0]["steps"])


def test_non_prisma_model_evidence_remains_distinguishable():
    files = [_file("models/user.js", "const User = mongoose.model('User', userSchema);\n")]

    models = _model_definitions(files)

    assert models[0]["name"] == "User"
    assert models[0].get("schema_source") != "prisma_schema"

