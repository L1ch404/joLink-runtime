package io.jolink.maven;

import java.util.Collection;
import java.util.List;
import org.apache.maven.artifact.resolver.filter.ArtifactFilter;
import org.apache.maven.artifact.resolver.filter.IncludesArtifactFilter;
import org.apache.maven.execution.MavenSession;
import org.apache.maven.plugin.BuildPluginManager;
import org.apache.maven.plugin.descriptor.MojoDescriptor;
import org.codehaus.plexus.component.configurator.expression.ExpressionEvaluator;
import org.codehaus.plexus.configuration.PlexusConfiguration;
import org.codehaus.plexus.util.xml.Xpp3Dom;

/** Resolve a Mojo parameter as Plexus does: evaluate its value, then its default if null. */
final class MojoParameters {
    /** The selected plugin supplies the matcher for full coordinates and
     * wildcards. Exact group:artifact needs no plugin realm (also offline). */
    static ArtifactFilter artifactFilter(List<String> patterns, MavenSession session, BuildPluginManager plugins,
            MojoDescriptor descriptor) throws Exception {
        if (patterns.stream().allMatch(p -> p.matches("[^:*?]+:[^:*?]+")))
            return new IncludesArtifactFilter(patterns);
        ClassLoader loader = plugins.getPluginRealm(session, descriptor.getPluginDescriptor());
        return (ArtifactFilter) loader.loadClass("org.apache.maven.shared.artifact.filter.PatternIncludesArtifactFilter")
                .getConstructor(Collection.class).newInstance(patterns);
    }

    static Object value(Xpp3Dom parameter, ExpressionEvaluator evaluator) throws Exception {
        return parameter == null ? null : value(parameter.getValue(), parameter.getAttribute("default-value"), evaluator);
    }

    static Object value(PlexusConfiguration parameter, ExpressionEvaluator evaluator) throws Exception {
        return parameter == null ? null : value(parameter.getValue(), parameter.getAttribute("default-value"), evaluator);
    }

    private static Object value(String expression, String fallback, ExpressionEvaluator evaluator) throws Exception {
        Object resolved = expression == null ? null : evaluator.evaluate(expression);
        return resolved == null && fallback != null ? evaluator.evaluate(fallback) : resolved;
    }
}
