package io.jolink.maven;

import java.io.File;
import java.util.*;
import org.apache.maven.artifact.resolver.filter.ArtifactFilter;
import org.apache.maven.model.Dependency;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.xpath.XPathConstants;
import javax.xml.xpath.XPathFactory;
import org.apache.maven.execution.MavenSession;
import org.apache.maven.lifecycle.internal.LifecycleExecutionPlanCalculator;
import org.apache.maven.lifecycle.internal.LifecycleTask;
import org.apache.maven.model.Resource;
import org.apache.maven.plugin.BuildPluginManager;
import org.apache.maven.plugin.MojoExecution;
import org.apache.maven.plugin.PluginParameterExpressionEvaluator;
import org.apache.maven.project.MavenProject;
import org.codehaus.plexus.util.xml.Xpp3Dom;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

/** Plugin inputs can name an attached reactor artifact without a Java dependency. */
final class ReactorAttachments {
    static final String DESCRIPTORS = "jolink.reactor.packageDescriptors";

    /** Late unpacking of versioned classes is for the multi-release JAR, not
     * the exploded class path seen by Maven compile/test. Require evidence
     * for every item; a mixed archive still needs its ordinary processing. */
    static boolean versionedOverlay(MavenSession session, MojoExecution consumer,
                                    LifecycleExecutionPlanCalculator plans) throws Exception {
        if (!"org.apache.maven.plugins".equals(consumer.getGroupId())
                || !"maven-dependency-plugin".equals(consumer.getArtifactId())
                || !"unpack".equals(consumer.getGoal())
                || "process-classes".equals(consumer.getLifecyclePhase())) return false;
        MavenProject current = session.getCurrentProject();
        Xpp3Dom config = consumer.getConfiguration(), items = config.getChild("artifactItems");
        if (items == null || items.getChildCount() == 0) return false;
        PluginParameterExpressionEvaluator reader = new PluginParameterExpressionEvaluator(session, consumer);
        File versions = new File(current.getBuild().getOutputDirectory(), "META-INF/versions").getCanonicalFile();
        Set<String> inputs = new LinkedHashSet<>(ExportBuildWorldMojo.contextPaths(current, DESCRIPTORS));
        for (Xpp3Dom item : items.getChildren()) {
            Xpp3Dom dir = item.getChild("outputDirectory");
            Object output = MojoParameters.value(dir == null ? config.getChild("outputDirectory") : dir, reader);
            if (output == null) return false;
            File base = reader.alignToBaseDirectory(new File(output.toString()));
            if (!visit(session, request(current, item, reader), plans, "package", inputs,
                    (assembly, producer, e) -> assembly.onlyVersions(base, versions))) return false;
        }
        current.setContextValue(DESCRIPTORS, new ArrayList<>(inputs));
        return true;
    }

    private boolean onlyVersions(File base, File versions) throws Exception {
        if (!nodes(root, "files|dependencySets|moduleSets|componentDescriptors|containerDescriptorHandlers").isEmpty())
            return false;
        List<Node> sets = nodes(root, "fileSets/fileSet");
        for (Node set : sets) {
            String output = values(set, "outputDirectory").stream().findFirst().orElse("");
            if (!new File(base, output).getCanonicalFile().toPath().startsWith(versions.toPath())) return false;
        }
        return !sets.isEmpty();
    }

    static void prepare(MavenSession session, MojoExecution consumer, LifecycleExecutionPlanCalculator plans,
            BuildPluginManager plugins, Set<String> inputs, ResourcePreparation resources) throws Exception {
        Xpp3Dom config = consumer.getConfiguration();
        Xpp3Dom items = config == null ? null : config.getChild("artifactItems");
        if (items == null) return;
        PluginParameterExpressionEvaluator reader = new PluginParameterExpressionEvaluator(session, consumer);
        for (Xpp3Dom item : items.getChildren("artifactItem")) {
            Dependency dep = request(session.getCurrentProject(), item, reader);
            if (dep.getClassifier() == null) continue;
            visit(session, dep, plans, consumer.getLifecyclePhase(), inputs, (assembly, producer, e) -> {
                assembly.trackSources(session, producer, resources, inputs, plugins, e);
                if (producer.getAttachedArtifacts().stream().noneMatch(a -> dep.getClassifier().equals(a.getClassifier())
                        && dep.getType().equals(a.getType()))) plugins.executeMojo(session, e);
                return true;
            });
        }
    }

    private interface Visitor {
        boolean accept(ReactorAttachments assembly, MavenProject producer, MojoExecution e) throws Exception;
    }

    private static boolean visit(MavenSession session, Dependency dep, LifecycleExecutionPlanCalculator plans,
                                 String phase, Set<String> inputs, Visitor visitor) throws Exception {
        if (dep.getVersion() == null) return false;
        MavenProject current = session.getCurrentProject();
        MavenProject producer = session.getProjectMap().get(dep.getGroupId() + ":" + dep.getArtifactId() + ":" + dep.getVersion());
        if (producer == null || producer == current || !"pom".equals(producer.getPackaging())) return false;
        try {
            session.setCurrentProject(producer);
            List<Object> tasks = Collections.singletonList(new LifecycleTask(phase));
            for (MojoExecution e : plans.calculateExecutionPlan(session, producer, tasks, false).getMojoExecutions()) {
                if (!"single".equals(e.getGoal()) || !"maven-assembly-plugin".equals(e.getArtifactId())
                        || !"org.apache.maven.plugins".equals(e.getGroupId())) continue;
                plans.setupMojoExecution(session, producer, e);
                Xpp3Dom config = e.getConfiguration();
                if (config == null || config.getChild("descriptors") == null) continue;
                PluginParameterExpressionEvaluator evaluator = new PluginParameterExpressionEvaluator(session, e);
                boolean append = !"false".equals(String.valueOf(MojoParameters.value(config.getChild("appendAssemblyId"), evaluator)));
                if (append != (dep.getClassifier() != null)) continue;
                for (Xpp3Dom descriptor : config.getChild("descriptors").getChildren()) {
                    File file = evaluator.alignToBaseDirectory(new File(String.valueOf(MojoParameters.value(descriptor, evaluator))));
                    if (!file.isFile()) continue;
                    ReactorAttachments assembly = new ReactorAttachments(file, evaluator);
                    if ((append && !assembly.values(assembly.root, "id").contains(dep.getClassifier()))
                            || !assembly.values(assembly.root, "formats/format").contains(dep.getType())) continue;
                    inputs.add(file.getCanonicalPath());
                    inputs.add(producer.getFile().getCanonicalPath());
                    return visitor.accept(assembly, producer, e);
                }
            }
            return false;
        } finally { session.setCurrentProject(current); }
    }

    // dependency:copy/unpack first match type and classifier in both lists,
    // then allow group:artifact only. A local reactor match is not a version.
    private static Dependency request(MavenProject project, Xpp3Dom item,
            PluginParameterExpressionEvaluator evaluator) throws Exception {
        Dependency request = new Dependency(); // Maven defaults type to jar.
        request.setGroupId(Objects.toString(MojoParameters.value(item.getChild("groupId"), evaluator), null));
        request.setArtifactId(Objects.toString(MojoParameters.value(item.getChild("artifactId"), evaluator), null));
        request.setClassifier(Objects.toString(MojoParameters.value(item.getChild("classifier"), evaluator), null));
        request.setType(Objects.toString(MojoParameters.value(item.getChild("type"), evaluator), "jar"));
        request.setVersion(Objects.toString(MojoParameters.value(item.getChild("version"), evaluator), null));
        if (request.getVersion() != null || request.getClassifier() == null) return request;
        List<Dependency> managed = project.getDependencyManagement() == null ? Collections.emptyList()
                : project.getDependencyManagement().getDependencies();
        for (boolean exact : new boolean[]{true, false}) {
            for (List<Dependency> dependencies : Arrays.asList(project.getDependencies(), managed)) {
                for (Dependency dep : dependencies) {
                    if (!dep.getGroupId().equals(request.getGroupId()) || !dep.getArtifactId().equals(request.getArtifactId())) continue;
                    if (exact && !dep.getManagementKey().equals(request.getManagementKey())) continue;
                    request.setVersion(dep.getVersion());
                    return request;
                }
            }
        }
        return request;
    }

    private final Node root;
    private final PluginParameterExpressionEvaluator evaluator;
    private final javax.xml.xpath.XPath xpath = XPathFactory.newInstance().newXPath();

    private ReactorAttachments(File file, PluginParameterExpressionEvaluator evaluator) throws Exception {
        DocumentBuilderFactory xml = DocumentBuilderFactory.newInstance();
        xml.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        root = xml.newDocumentBuilder().parse(file).getDocumentElement();
        this.evaluator = evaluator;
    }

    private List<Node> nodes(Node parent, String path) throws Exception {
        NodeList matched = (NodeList) xpath.evaluate(path, parent, XPathConstants.NODESET);
        List<Node> result = new ArrayList<>();
        for (int i = 0; i < matched.getLength(); i++) result.add(matched.item(i));
        return result;
    }

    private List<String> values(Node parent, String path) throws Exception {
        List<String> values = new ArrayList<>();
        for (Node n : nodes(parent, path)) {
            Object value = evaluator.evaluate(n.getTextContent().trim());
            if (value != null) values.add(value.toString());
        }
        return values;
    }

    // Maven builds and attaches the archive. Only export input selections to
    // the same file cache as ordinary resource goals.
    private void trackSources(MavenSession session, MavenProject producer, ResourcePreparation resources,
            Set<String> inputs, BuildPluginManager plugins, MojoExecution execution) throws Exception {
        trackSets(root, producer, resources);
        for (String source : values(root, "files/file/source"))
            inputs.add(evaluator.alignToBaseDirectory(new File(source)).getCanonicalPath());
        for (Node set : nodes(root, "moduleSets/moduleSet")) {
            List<Node> sources = nodes(set, "sources");
            if (sources.isEmpty()) continue;
            List<String> patterns = values(set, "includes/include");
            ArtifactFilter include = patterns.isEmpty() ? a -> true
                    : MojoParameters.artifactFilter(patterns, session, plugins, execution.getMojoDescriptor());
            ArtifactFilter exclude = MojoParameters.artifactFilter(values(set, "excludes/exclude"),
                    session, plugins, execution.getMojoDescriptor());
            for (MavenProject module : session.getProjects()) {
                if (!include.include(module.getArtifact()) || exclude.include(module.getArtifact())) continue;
                for (Node source : sources) trackSets(source, module, resources);
            }
        }
    }

    private void trackSets(Node parent, MavenProject module, ResourcePreparation resources) throws Exception {
        for (Node set : nodes(parent, "fileSets/fileSet")) {
            String dir = values(set, "directory").stream().findFirst().orElse(".");
            File base = new File(dir);
            if (!base.isAbsolute()) base = new File(module.getBasedir(), dir);
            Resource tree = new Resource();
            tree.setDirectory(base.getCanonicalPath());
            tree.setIncludes(values(set, "includes/include"));
            tree.setExcludes(values(set, "excludes/exclude"));
            resources.addSelection(tree);
        }
    }
}
