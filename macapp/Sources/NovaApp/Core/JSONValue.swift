import Foundation

/// Any JSON value: setting values, request bodies and the lines on Nova's local sockets.
nonisolated enum JSONValue: Codable, Hashable, Sendable {
    case null, bool(Bool), number(Double), string(String), array([JSONValue]), object([String: JSONValue])

    init(from decoder: Decoder) throws {
        let box = try decoder.singleValueContainer()
        if box.decodeNil() { self = .null }
        else if let v = try? box.decode(Bool.self) { self = .bool(v) }
        else if let v = try? box.decode(Double.self) { self = .number(v) }
        else if let v = try? box.decode(String.self) { self = .string(v) }
        else if let v = try? box.decode([JSONValue].self) { self = .array(v) }
        else { self = .object(try box.decode([String: JSONValue].self)) }
    }

    func encode(to encoder: Encoder) throws {
        var box = encoder.singleValueContainer()
        switch self {
        case .null: try box.encodeNil()
        case .bool(let v): try box.encode(v)
        case .number(let v):
            if v == v.rounded(), abs(v) < 1e15 { try box.encode(Int64(v)) } else { try box.encode(v) }
        case .string(let v): try box.encode(v)
        case .array(let v): try box.encode(v)
        case .object(let v): try box.encode(v)
        }
    }

    subscript(key: String) -> JSONValue? {
        if case .object(let fields) = self { fields[key] } else { nil }
    }

    var string: String? { if case .string(let v) = self { v } else { nil } }
    var number: Double? { if case .number(let v) = self { v } else { nil } }
    var bool: Bool? { if case .bool(let v) = self { v } else { nil } }
    var strings: [String]? { if case .array(let v) = self { v.compactMap(\.string) } else { nil } }

    /// The value as it reads in a text field.
    var text: String {
        switch self {
        case .null: ""
        case .bool(let v): v ? "On" : "Off"
        case .number(let v): v.formatted(.number.grouping(.never).precision(.fractionLength(0...4)))
        case .string(let v): v
        case .array(let v): v.map(\.text).joined(separator: ", ")
        case .object: ""
        }
    }
}

nonisolated extension JSONValue: ExpressibleByStringLiteral, ExpressibleByBooleanLiteral, ExpressibleByDictionaryLiteral {
    init(stringLiteral value: String) { self = .string(value) }
    init(booleanLiteral value: Bool) { self = .bool(value) }
    init(dictionaryLiteral elements: (String, JSONValue)...) {
        self = .object(Dictionary(elements, uniquingKeysWith: { $1 }))
    }
}
