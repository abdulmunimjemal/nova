import SwiftUI

/// From the macOS 27 SDK on, `@State` is a macro whose compiler plugin ships only with Xcode. This name picks
/// the property wrapper behind it, so Nova builds with the Command Line Tools alone.
typealias ViewState = SwiftUI.State
