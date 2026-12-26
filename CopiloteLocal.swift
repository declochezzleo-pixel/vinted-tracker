// Un appel isolé par question. Le modèle ne reçoit aucun outil d'écriture.
import Foundation
import FoundationModels

struct Request: Decodable {
    let instructions: String
    let prompt: String
    let routes: [String]
    let planning: Bool?
}

@main
struct CopiloteLocal {
    static func main() async {
        do { try await respond() }
        catch { exit(3) }
    }

    static func respond() async throws {
        guard case .available = SystemLanguageModel.default.availability else { exit(2) }
        let input = try JSONDecoder().decode(Request.self, from: FileHandle.standardInput.readDataToEndOfFile())
        let session = LanguageModelSession(instructions: input.instructions)
        if input.planning == true {
            typealias Schema = DynamicGenerationSchema
            let plan = Schema(name: "Plan", properties: [
                .init(name: "demande", description: "Reformule la dernière demande en français, en une phrase courte. Résous les pronoms. N’invente aucun critère.", schema: Schema(type: String.self)),
                .init(name: "source", description: "Outil principal indispensable", schema: Schema(name: "Principal", anyOf: input.routes)),
                .init(name: "complement", description: "aucun sauf si une deuxième source est indispensable", schema: Schema(name: "Complement", anyOf: ["aucun"] + input.routes)),
                .init(name: "angle", description: "Intention précise. Défaut si l'objectif est différent. Pour une dépense future choisis sourcing. Pour un bilan passé choisis l'angle du carnet.", schema: Schema(name: "Angle", anyOf: ["defaut","sourcing","rotation","petit_budget","forte_marge","capital_immobilise","meilleur_mois","pertes","plan_objectif","autre_piste","expliquer_piste"])),
                .init(name: "operation", description: "Action attendue", schema: Schema(name: "Operation", anyOf: ["mesurer","comparer","recommander","expliquer","preciser"]))
            ])
            let schema = try GenerationSchema(root: plan, dependencies: [])
            let response = try await session.respond(to: input.prompt, schema: schema,
                options: GenerationOptions(sampling: .greedy, maximumResponseTokens: 165))
            print(response.content.jsonString)
        } else if !input.routes.isEmpty {
            let root = DynamicGenerationSchema(name: "Sujet", anyOf: input.routes)
            let schema = try GenerationSchema(root: root, dependencies: [])
            let response = try await session.respond(to: input.prompt, schema: schema,
                options: GenerationOptions(sampling: .greedy))
            print(try response.content.value(String.self))
        } else {
            let response = try await session.respond(to: input.prompt,
                options: GenerationOptions(sampling: .greedy, maximumResponseTokens: 320))
            print(response.content)
        }
    }
}
